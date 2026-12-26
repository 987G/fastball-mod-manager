import dataclasses
import http.client
import json
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest import mock

from app import applier, __main__ as app_main
from app import builder, config, extras, fastball, launcher, mods, server
from tests import make_game, test_extras

REAL_BUILD_STATE = builder.state

ALPHA = {"name": "Alpha", "order": 10, "art": "ART_A", "profile": "own", "description": "a",
         "files": {"cwd": "{mod}", "install": ["x"], "uninstall": ["x"], "status": ["x"],
                   "installed_when": "yes"},
         "runtime": {"branch": "br/alpha", "env_on": {}, "env_off": {}},
         "server": {"cwd": "{mod}", "cmd": ["x"], "ready": "ok"}}
BETA = {"name": "Beta", "order": 20, "art": "ART_B", "description": "b",
        "needs": ["alpha"], "folders": {"faces": "faces"},
        "runtime": {"branch": "br/beta", "env_on": {}, "env_off": {}}}
BUILD_STATE = {"exe": None, "built_from": None, "needed": {}, "up_to_date": False,
               "last_error": None}


_REAL_IN_GAME = applier.in_game


def _in_game(mod, settings, all_mods, profile=None):
    return (_REAL_IN_GAME(mod, settings, all_mods, profile) if mods.is_layer_mod(mod) or not mod.has_files
            else applier.is_installed(mod, settings, profile))


class ServerTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        root = Path(self._tmp.name)
        self.game = root / "MLB The Show 26"
        (self.game / "game" / "romfs" / "CROSS" / "LIVE").mkdir(parents=True)
        (self.game / "mlb.exe").write_bytes(b"MZ")
        (self.game / "game" / "romfs" / "CROSS" / "LIVE" / "ART_A.WEBP").write_bytes(b"RIFFwebp")
        (root / "secret.txt").write_text("secret", encoding="utf-8")
        for mod_id, manifest in (("alpha", ALPHA), ("beta", BETA)):
            (root / "mods" / mod_id).mkdir(parents=True)
            (root / "mods" / mod_id / "mod.json").write_text(json.dumps(manifest), encoding="utf-8")
        self.web = root / "web"
        self.web.mkdir()
        (self.web / "index.html").write_text("<p>hi</p>", encoding="utf-8")
        (self.web / "app.js").write_text("1;", encoding="utf-8")
        self.state = root / "state"
        self.settings = dataclasses.replace(
            config.Settings(), game=self.game, mods=root / "mods", state=self.state,
            build_out=root / "build", build_wt=root / "build-wt",  # no built-in patch file there
            profile_override=None, always_combined_exe=False)
        self.settings_path = self.state / "settings.json"
        patches = [
            mock.patch("app.builder.state", return_value=BUILD_STATE),
            mock.patch("app.applier.is_installed", return_value=True),
            mock.patch("app.applier.in_game", _in_game),   # a script mod that is off: as the line above says
            mock.patch("app.procs.running_games", return_value=[]),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        drives = mock.patch("app.config.drive_candidates", return_value=[])  # no real drive scan
        drives.start()
        self.addCleanup(drives.stop)
        self.app = server.App(self.settings, self.settings_path, web=self.web)
        self.httpd = server.make_server(self.app, 0)
        self.base = f"http://127.0.0.1:{self.httpd.server_address[1]}"
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        self.addCleanup(self.httpd.server_close)
        self.addCleanup(self.httpd.shutdown)

    def request(self, path, body=None, raw=False, headers=None):
        data = None if body is None else json.dumps(body).encode()
        sent = {} if body is None else {"Content-Type": "application/json"}
        sent.update(headers or {})
        req = urllib.request.Request(self.base + path, data=data, headers=sent,
                                     method="GET" if body is None else "POST")
        try:
            with urllib.request.urlopen(req, timeout=10) as resp:
                content, code, headers = resp.read(), resp.status, resp.headers
        except urllib.error.HTTPError as err:
            content, code, headers = err.read(), err.code, err.headers
            err.close()
        return code, (content if raw else json.loads(content or b"null")), headers

    def test_server_binds_localhost_only(self):
        self.assertEqual(self.httpd.server_address[0], "127.0.0.1")
        with self.assertRaises(OSError):
            server.make_server(self.app, self.httpd.server_address[1])

    def test_state_lists_mods(self):
        code, body, _ = self.request("/api/state?refresh=1")
        self.assertEqual(code, 200)
        self.assertEqual([m["id"] for m in body["mods"]], ["alpha", "beta"])
        alpha, beta = body["mods"]
        self.assertEqual(alpha, {"id": "alpha", "name": "Alpha", "description": "a", "art": "ART_A",
                                 "on": True, "installed": True, "status_error": None,
                                 "status_note": None, "redo": False, "has_files": True,
                                 "has_runtime": True, "branch": "br/alpha",
                                 "has_server": True, "own_profile": True,
                                 "has_patches": False, "has_code": False, "art_url": "/art/ART_A",
                                 "card_url": None, "card_text": None, "features": None,
                                 "version": None, "needs": [], "folders": [],
                                 "author": "", "jerseys": False, "keep_normals": False,
                                 "kinds": ["Gameplay"], "preview": False,
                                 "blocked": None, "always_off": False, "roster_note": None, "position": 0,
                                 "wins_over": {}, "pending": False, "editable": True, "code_cant_run": False})
        self.assertEqual(beta["needs"], [{"id": "alpha", "name": "Alpha", "on": True}])
        self.assertEqual(beta["folders"], ["faces"])
        self.assertIsNone(beta["installed"])  # no file part: nothing to install
        self.assertFalse(beta["has_server"])
        self.assertFalse(beta["has_files"])
        self.assertEqual(body["selected"], ["alpha", "beta"])
        self.assertEqual(body["session"], {"status": "idle", "message": "", "last_line": None,
                                           "progress": None})
        self.assertEqual(body["build"], BUILD_STATE)
        self.assertEqual(body["profile"], str(self.game / "profile-alpha"))
        self.assertEqual(body["games_running"], [])

    def test_switch_only_mod_has_no_branch(self):
        folder = self.settings.mods / "gamma"
        folder.mkdir()
        (folder / "mod.json").write_text(json.dumps(
            {"name": "Gamma", "order": 30,
             "runtime": {"env_on": {"MLB_OFFLINE_PACKAGES": "1"},
                         "env_off": {"MLB_OFFLINE_PACKAGES": "0"}}}), encoding="utf-8")
        _, body, _ = self.request("/api/state?refresh=1")
        gamma = next(m for m in body["mods"] if m["id"] == "gamma")
        self.assertIsNone(gamma["branch"])
        self.assertTrue(gamma["has_runtime"])

    def _state_with_games(self, games):
        self.app._games = (float("-inf"), [])  # force a fresh process query
        with mock.patch("app.procs.running_games", return_value=games):
            _, body, _ = self.request("/api/state")
        return body

    def test_state_play_gate_without_games(self):
        body = self._state_with_games([])
        self.assertIsNone(body["play_block"])
        self.assertIsNone(body["play_note"])

    def test_state_play_note_beside_one_test_copy(self):
        body = self._state_with_games([{"pid": 4242, "exe": r"C:\scratch\perktest\mlb.exe"}])
        self.assertIsNone(body["play_block"])
        self.assertIn("4242", body["play_note"])
        self.assertIn("mod files", body["play_note"])

    def test_state_play_blocked_by_own_game(self):
        body = self._state_with_games([{"pid": 4242, "exe": str(self.game / "mlb.exe")}])
        self.assertIn("4242", body["play_block"])
        self.assertIsNone(body["play_note"])

    def test_state_play_note_beside_three_copies_blocked_by_four(self):
        three = [{"pid": n, "exe": rf"C:\{c}\mlb.exe"} for n, c in ((1, "a"), (2, "b"), (3, "c"))]
        body = self._state_with_games(three)
        self.assertIsNone(body["play_block"])
        self.assertIn("3 test copies", body["play_note"])
        body = self._state_with_games(three + [{"pid": 4, "exe": r"C:\d\mlb.exe"}])
        self.assertIn("PID 4", body["play_block"])
        self.assertIsNone(body["play_note"])

    def test_failing_status_check_is_unknown_with_error(self):
        from app import applier
        _, body, _ = self.request("/api/state")
        self.assertEqual((body["mods"][0]["installed"], body["mods"][0]["status_error"]),
                         (None, None))  # not checked yet: "checking"
        failed = applier.StepFailed("alpha", "boom", what="status check failed (exit 2)")
        with mock.patch("app.applier.is_installed", side_effect=failed):
            _, body, _ = self.request("/api/state?refresh=1")
        alpha = body["mods"][0]
        self.assertIsNone(alpha["installed"])
        self.assertIn("status check failed (exit 2): boom", alpha["status_error"])
        _, body, _ = self.request("/api/state?refresh=1")  # a good check clears it
        self.assertEqual((body["mods"][0]["installed"], body["mods"][0]["status_error"]),
                         (True, None))

    def test_state_flags_mods_with_a_forced_redo(self):
        self.state.mkdir(exist_ok=True)
        (self.state / "journal.json").write_text(json.dumps(
            [{"step": ["install", "alpha"], "status": "failed", "output": "boom"},
             {"step": ["install", "beta"], "status": "running", "output": ""}]),
            encoding="utf-8")
        _, body, _ = self.request("/api/state")
        alpha, beta = body["mods"]
        self.assertIs(alpha["redo"], True)
        self.assertIs(beta["redo"], False)  # no file part: nothing to redo

    def test_state_skips_the_journal_while_busy(self):
        self.state.mkdir(exist_ok=True)
        (self.state / "journal.json").write_text(json.dumps(
            [{"step": ["install", "alpha"], "status": "running", "output": ""}]),
            encoding="utf-8")
        for status in sorted(launcher.BUSY):
            with self.subTest(status=status):
                self.app.session.set(status, "busy")
                with mock.patch("app.applier.pending_from_journal",
                                side_effect=AssertionError("journal read while busy")) as pending:
                    code, body, _ = self.request("/api/state")
                self.assertEqual(code, 200)
                pending.assert_not_called()
                self.assertEqual([m["redo"] for m in body["mods"]], [False, False])
        self.app.session.set("idle", "")
        _, body, _ = self.request("/api/state")
        self.assertIs(body["mods"][0]["redo"], True)  # idle again: the journal is read

    def test_state_does_not_run_status_scripts_without_refresh(self):
        from app import applier
        self.request("/api/state")
        applier.is_installed.assert_not_called()

    def test_state_survives_build_state_error(self):
        with mock.patch("app.builder.state", side_effect=builder.BuildFailed("no branch br/x")):
            code, body, _ = self.request("/api/state")
        self.assertEqual(code, 200)
        self.assertEqual(body["build"], {"error": "no branch br/x"})
        self.assertEqual(len(body["mods"]), 2)

    def test_state_survives_manifest_error(self):
        with mock.patch("app.mods.load_all", side_effect=mods.ManifestError("mod 'x': bad")):
            code, body, _ = self.request("/api/state")
        self.assertEqual(code, 200)
        self.assertEqual(body["mods"], [])
        self.assertIn("bad", body["error"])

    def test_state_has_last_session_line(self):
        self.app.session.set("building", "Building the combined game exe ...")
        self.app.session.add("[120/333] CC runtime/mlb/hid.c")
        _, body, _ = self.request("/api/state")
        self.assertEqual(body["session"]["last_line"], "[120/333] CC runtime/mlb/hid.c")
        self.assertEqual(body["session"]["status"], "building")

    # backup-profile -----------------------------------------------------------
    def make_profile(self):
        profile = self.game / "profile-alpha"  # alpha has its own profile and is selected
        (profile / "saves").mkdir(parents=True)
        (profile / "saves" / "a.dat").write_bytes(b"save")
        (profile / "profile.lock").write_bytes(b"lock")
        return profile

    def test_backup_profile_copies_without_lock(self):
        profile = self.make_profile()
        code, body, _ = self.request("/api/backup-profile", {})
        self.assertEqual(code, 200)
        backup = Path(body["path"])
        self.assertEqual(backup.parent, profile.parent)
        self.assertRegex(backup.name, r"^profile-alpha-backup-\d{8}-\d{6}$")
        self.assertEqual((backup / "saves" / "a.dat").read_bytes(), b"save")
        self.assertFalse((backup / "profile.lock").exists())
        self.assertTrue((profile / "profile.lock").exists())  # source untouched

    def test_backup_profile_twice_in_a_second_keeps_both(self):
        self.make_profile()
        with mock.patch("app.actions._stamp", return_value="20261116-120000"):
            _, first, _ = self.request("/api/backup-profile", {})
            code, second, _ = self.request("/api/backup-profile", {})
        self.assertEqual(code, 200)
        self.assertNotEqual(first["path"], second["path"])
        self.assertTrue(Path(first["path"]).is_dir() and Path(second["path"]).is_dir())

    def test_backup_profile_refused_while_game_runs(self):
        self.make_profile()
        games = [{"pid": 4242, "exe": r"C:\g\mlb.exe"}]
        with mock.patch("app.procs.running_games", return_value=games):
            code, body, _ = self.request("/api/backup-profile", {})
        self.assertEqual(code, 409)
        self.assertIn("4242", body["error"])
        self.assertEqual([p.name for p in self.game.iterdir() if "backup" in p.name], [])

    def test_backup_profile_refused_while_busy(self):
        self.make_profile()
        self.assertTrue(self.app.session.claim())
        code, _, _ = self.request("/api/backup-profile", {})
        self.assertEqual(code, 409)

    def test_backup_profile_missing_profile(self):
        code, body, _ = self.request("/api/backup-profile", {})
        self.assertEqual(code, 404)
        self.assertIn("profile-alpha", body["error"])

    # open -----------------------------------------------------------------------
    def open_ok(self, what):
        with mock.patch("os.startfile", create=True) as startfile:
            code, body, _ = self.request("/api/open", {"what": what})
        self.assertEqual(code, 200, body)
        startfile.assert_called_once()
        return Path(startfile.call_args.args[0])

    def test_open_whitelisted_folders(self):
        self.make_profile()
        (self.settings.build_out).mkdir(parents=True)
        self.assertEqual(self.open_ok("profile"), self.game / "profile-alpha")
        self.assertEqual(self.open_ok("mods"), self.settings.mods)
        self.assertEqual(self.open_ok("mod:beta"), self.settings.mods / "beta")
        self.assertEqual(self.open_ok("logs"), self.state / "logs")  # created if missing
        self.assertEqual(self.open_ok("build"), self.settings.build_out)

    def test_open_a_mods_named_folder(self):
        faces = self.settings.mods / "beta" / "faces"
        faces.mkdir()
        self.assertEqual(self.open_ok("mod:beta:faces"), faces.resolve())
        for what in ("mod:beta:nope", "mod:alpha:faces", "mod:nope:faces"):
            with mock.patch("os.startfile", create=True) as startfile:
                code, _, _ = self.request("/api/open", {"what": what})
            self.assertEqual(code, 400, what)
            startfile.assert_not_called()

    def test_open_a_mods_named_folder_creates_it(self):
        """A mod's declared folder is made when missing (before the mod's own install ever ran)."""
        faces = self.settings.mods / "beta" / "faces"
        self.assertFalse(faces.exists())
        self.assertEqual(self.open_ok("mod:beta:faces"), faces.resolve())
        self.assertTrue(faces.is_dir())
        # nothing else is made: an unknown name is refused before any folder is created
        with mock.patch("os.startfile", create=True):
            code, _, _ = self.request("/api/open", {"what": "mod:beta:nope"})
        self.assertEqual(code, 400)
        self.assertFalse((self.settings.mods / "beta" / "nope").exists())

    def test_play_blocked_while_a_needed_mod_is_off(self):
        self.request("/api/select", {"id": "alpha", "on": False})
        _, body, _ = self.request("/api/state")
        self.assertEqual(body["play_block"], "Beta needs Alpha switched on.")
        self.assertEqual(body["mods"][1]["needs"], [{"id": "alpha", "name": "Alpha", "on": False}])
        self.request("/api/select", {"id": "beta", "on": False})
        _, body, _ = self.request("/api/state")
        self.assertIsNone(body["play_block"])

    def test_open_refuses_anything_else(self):
        for what in (r"C:\Windows", "mod:nope", "mod:../alpha", "", None, 5, "state"):
            with mock.patch("os.startfile", create=True) as startfile:
                code, _, _ = self.request("/api/open", {"what": what})
            self.assertEqual(code, 400, what)
            startfile.assert_not_called()

    def test_open_missing_folder_is_404(self):
        with mock.patch("os.startfile", create=True) as startfile:
            code, _, _ = self.request("/api/open", {"what": "build"})
        self.assertEqual(code, 404)
        startfile.assert_not_called()

    def test_select_persists(self):
        code, body, _ = self.request("/api/select", {"id": "beta", "on": False})
        self.assertEqual(code, 200)
        saved = json.loads((self.state / "selection.json").read_text(encoding="utf-8"))
        self.assertEqual(saved, ["alpha"])
        _, body, _ = self.request("/api/state")
        self.assertEqual(body["selected"], ["alpha"])
        self.assertEqual([m["on"] for m in body["mods"]], [True, False])
        self.request("/api/select", {"id": "beta", "on": True})
        saved = json.loads((self.state / "selection.json").read_text(encoding="utf-8"))
        self.assertEqual(saved, ["alpha", "beta"])

    def test_select_writes_atomically(self):
        with mock.patch("app.config.write_json_atomic",
                        wraps=config.write_json_atomic) as write:
            self.request("/api/select", {"id": "beta", "on": False})
        write.assert_called_once_with(self.state / "selection.json", ["alpha"])

    def write_selection(self, text):
        self.state.mkdir(parents=True, exist_ok=True)
        (self.state / "selection.json").write_text(text, encoding="utf-8")

    def test_unreadable_selection_keeps_mods_off_and_says_so(self):
        for text in ("[\"alpha\", ", '{"alpha": true}', "[1]"):
            with self.subTest(text=text):
                self.write_selection(text)
                code, body, _ = self.request("/api/state")
                self.assertEqual(code, 200)
                self.assertEqual(body["selected"], [])
                self.assertEqual([m["on"] for m in body["mods"]], [False, False])
                self.assertIn("selection.json", body["error"])

    def test_play_refused_with_unreadable_selection(self):
        self.write_selection("[\"alpha\", ")
        with mock.patch("app.launcher.start") as start:
            code, body, _ = self.request("/api/play", {})
        self.assertEqual(code, 409)
        self.assertIn("selection.json", body["error"])
        start.assert_not_called()

    def test_select_rewrites_an_unreadable_selection(self):
        self.write_selection("garbage")
        code, body, _ = self.request("/api/select", {"id": "beta", "on": True})
        self.assertEqual((code, body["selected"]), (200, ["beta"]))
        _, body, _ = self.request("/api/state")
        self.assertNotIn("error", body)
        self.assertEqual(body["selected"], ["beta"])

    def test_select_rejects_unknown_id(self):
        code, body, _ = self.request("/api/select", {"id": "nope", "on": True})
        self.assertEqual(code, 400)
        self.assertIn("nope", body["error"])
        code, _, _ = self.request("/api/select", {"id": "alpha", "on": "yes"})
        self.assertEqual(code, 400)
        self.assertFalse((self.state / "selection.json").exists())

    def test_art_serves_webp(self):
        code, content, headers = self.request("/art/ART_A", raw=True)
        self.assertEqual(code, 200)
        self.assertEqual(content, b"RIFFwebp")
        self.assertEqual(headers["Content-Type"], "image/webp")
        self.assertIn("max-age", headers["Cache-Control"])
        code, _, _ = self.request("/art/NOT_THERE", raw=True)
        self.assertEqual(code, 404)

    def test_mod_art_file_is_served_by_mod_id(self):
        folder = self.settings.mods / "pictured"
        folder.mkdir()
        (folder / "mod.json").write_text(json.dumps({"name": "Pictured", "art": "art.png"}), encoding="utf-8")
        (folder / "art.png").write_bytes(b"\x89PNGdata")
        code, body, _ = self.request("/api/state")
        urls = {m["id"]: m["art_url"] for m in body["mods"]}
        self.assertEqual(urls["pictured"], "/modart/pictured")
        self.assertEqual(urls["alpha"], f"/art/{ALPHA['art']}" if ALPHA.get("art") else None)
        code, content, headers = self.request("/modart/pictured", raw=True)
        self.assertEqual((code, content), (200, b"\x89PNGdata"))
        self.assertEqual(headers["Content-Type"], "image/png")
        for path in ("/modart/alpha", "/modart/nope", "/modart/..%2Fsecret.txt", "/modart/"):
            code, _, _ = self.request(path, raw=True)
            self.assertEqual(code, 404, path)

    def test_title_card_and_features_reach_the_page(self):
        folder = self.settings.mods / "carded"
        (folder / "release").mkdir(parents=True)
        (folder / "mod.json").write_text(json.dumps(
            {"name": "Carded", "card": "release/title-card.png", "features": "release/features.md"}),
            encoding="utf-8")
        (folder / "release" / "title-card.png").write_bytes(b"\x89PNGcard")
        (folder / "release" / "features.md").write_text("**When**\n- **Draft:** a pick\n", encoding="utf-8")
        _, body, _ = self.request("/api/state")
        by_id = {m["id"]: m for m in body["mods"]}
        self.assertEqual(by_id["carded"]["card_url"], "/modcard/carded")
        self.assertEqual(by_id["carded"]["features"],
                         [{"title": "When", "blocks": [{"bullet": "**Draft:** a pick", "sub": []}]}])
        self.assertIsNone(by_id["alpha"]["card_url"])
        self.assertIsNone(by_id["alpha"]["features"])
        code, content, headers = self.request("/modcard/carded", raw=True)
        self.assertEqual((code, content), (200, b"\x89PNGcard"))
        self.assertEqual(headers["Content-Type"], "image/png")
        for path in ("/modcard/alpha", "/modcard/nope", "/modcard/..%2Fsecret.txt", "/modcard/"):
            code, _, _ = self.request(path, raw=True)
            self.assertEqual(code, 404, path)

    def test_state_carries_card_text(self):
        folder = self.settings.mods / "texted"
        (folder / "release").mkdir(parents=True)
        (folder / "mod.json").write_text(json.dumps(
            {"name": "Texted++", "art": "ART_A", "card": "release/card.json"}), encoding="utf-8")
        text = {"tagline": "A line", "highlights": [["Head", "rest"], ["Two", "more"]], "note": "Pass."}
        (folder / "release" / "card.json").write_text(json.dumps(text), encoding="utf-8")
        _, body, _ = self.request("/api/state")
        by_id = {m["id"]: m for m in body["mods"]}
        self.assertEqual(by_id["texted"]["card_text"], text)
        self.assertIsNone(by_id["texted"]["card_url"])  # no picture: the page draws the card
        self.assertEqual(by_id["texted"]["art_url"], "/art/ART_A")
        self.assertIsNone(by_id["alpha"]["card_text"])

    def test_art_rejects_path_tricks(self):
        for path in ("/art/..%5Cfoo", "/art/..%2F..%2Fsecret", "/art/art_a", "/art/ART_A.WEBP", "/art/"):
            code, _, _ = self.request(path, raw=True)
            self.assertEqual(code, 400, path)

    def test_static_files(self):
        code, content, headers = self.request("/", raw=True)
        self.assertEqual((code, content), (200, b"<p>hi</p>"))
        self.assertIn("text/html", headers["Content-Type"])
        code, _, headers = self.request("/app.js", raw=True)
        self.assertEqual(code, 200)
        self.assertIn("javascript", headers["Content-Type"])
        code, _, _ = self.request("/missing.css", raw=True)
        self.assertEqual(code, 404)

    def test_static_refuses_traversal(self):
        for path in ("/..%5Csecret.txt", "/..%2Fsecret.txt", "/%2e%2e/secret.txt",
                     "/C:%5CWindows%5Cwin.ini"):
            code, content, _ = self.request(path, raw=True)
            self.assertIn(code, (400, 404), path)
            self.assertNotEqual(content, b"secret")

    def test_logs_tail(self):
        logs = self.state / "logs"
        logs.mkdir(parents=True)
        (logs / "build.log").write_text("".join(f"line {i}\n" for i in range(5000)),
                                        encoding="utf-8")
        code, body, _ = self.request("/api/logs?which=build&lines=3")
        self.assertEqual(code, 200)
        self.assertEqual(body["which"], "build")
        self.assertEqual(body["path"], str(logs / "build.log"))
        self.assertEqual(body["lines"], ["line 4997", "line 4998", "line 4999"])
        _, body, _ = self.request("/api/logs?which=build&lines=99999")
        self.assertEqual(len(body["lines"]), 2000)
        self.assertEqual(body["lines"][-1], "line 4999")
        _, body, _ = self.request("/api/logs?which=build&lines=0")
        self.assertEqual(body["lines"], ["line 4999"])
        _, body, _ = self.request("/api/logs?which=server")
        self.assertEqual(body["lines"], [])

    def test_logs_rejects_unknown_which(self):
        code, _, _ = self.request("/api/logs?which=..%5Csecret")
        self.assertEqual(code, 400)
        code, _, _ = self.request("/api/logs?which=build&lines=abc")
        self.assertEqual(code, 400)

    def test_game_log_follows_selection(self):
        _, body, _ = self.request("/api/logs?which=game")
        self.assertEqual(body["path"], str(self.settings.build_out / "logs" / "mlb.log"))
        (self.state).mkdir(parents=True, exist_ok=True)
        (self.state / "selection.json").write_text("[]", encoding="utf-8")
        _, body, _ = self.request("/api/logs?which=game")
        self.assertEqual(body["path"], str(self.game / "logs" / "mlb.log"))

    def _dev_mode(self):
        """A source clone in the settings: the real build state reads branch heads."""
        clone = Path(self._tmp.name) / "recomp"
        (clone / ".git").mkdir(parents=True)
        self.app.settings.recomp = clone

    def _add_patch_mod(self):
        folder = Path(self.settings.mods) / "gamma"
        folder.mkdir()
        (folder / "mod.json").write_text(json.dumps(
            {"name": "Gamma", "order": 30, "patches": "patches.txt"}), encoding="utf-8")
        (folder / "patches.txt").write_text("set ev MLB_EV 1\nsite ev main 10 1 2\n",
                                            encoding="utf-8")

    def test_patch_only_selection_plays_the_combined_exe(self):
        self._add_patch_mod()
        self.state.mkdir(parents=True, exist_ok=True)
        (self.state / "selection.json").write_text('["gamma"]', encoding="utf-8")
        _, body, _ = self.request("/api/logs?which=game")
        self.assertEqual(body["path"], str(self.settings.build_out / "logs" / "mlb.log"))

    def test_state_flags_patch_mods_and_lists_patch_sets(self):
        self._dev_mode()
        self._add_patch_mod()
        with mock.patch("app.builder.state", REAL_BUILD_STATE), \
                mock.patch("app.builder.heads", side_effect=lambda b, s, missing_ok=(): {k: "a" * 40 for k in b}):
            _, body, _ = self.request("/api/state")
        flags = {m["id"]: m["has_patches"] for m in body["mods"]}
        self.assertEqual(flags, {"alpha": False, "beta": False, "gamma": True})
        self.assertEqual(body["build"]["patch_sets"],
                         [{"mod": "gamma", "name": "ev", "env": "MLB_EV", "default": 1}])
        self.assertIn("patches", body["build"]["needed"])
        self.assertEqual(body["build"]["code_cant_run"], [])   # gamma's set can run

    def test_settings_get_and_post(self):
        code, body, _ = self.request("/api/settings")
        self.assertEqual(code, 200)
        self.assertEqual(body["game"], str(self.game))
        self.assertEqual(body["port"], 8645)
        code, body, _ = self.request("/api/settings", {"packages_port": 10011,
                                                       "always_combined_exe": True})
        self.assertEqual(code, 200)
        self.assertEqual(body["packages_port"], 10011)
        self.assertEqual(self.app.settings.packages_port, 10011)
        self.assertTrue(self.app.settings.always_combined_exe)
        saved = json.loads(self.settings_path.read_text(encoding="utf-8"))
        self.assertEqual(saved["packages_port"], 10011)
        self.assertEqual(saved["game"], str(self.game))

    def test_settings_roundtrip_release_keys(self):
        code, body, _ = self.request("/api/settings")
        self.assertEqual((body["release_source"], body["recomp"], body["setup"]), ("", None, None))
        self.assertEqual(body["runtime_dir"], str(config.MANAGER / "runtime"))
        runtime = Path(self._tmp.name) / "runtime"
        code, body, _ = self.request("/api/settings", {
            "release_source": r"D:\release", "runtime_dir": str(runtime),
            "setup": r"D:\Setup", "recomp": None, "build_wt": None, "theshow": None})
        self.assertEqual(code, 200, body)
        self.assertEqual((body["release_source"], body["runtime_dir"], body["setup"]),
                         (r"D:\release", str(runtime), r"D:\Setup"))
        self.assertEqual(self.app.settings.runtime_dir, runtime)
        saved = json.loads(self.settings_path.read_text(encoding="utf-8"))
        self.assertEqual((saved["release_source"], saved["recomp"]), (r"D:\release", None))
        code, body, _ = self.request("/api/settings", {"release_source": ""})
        self.assertEqual((code, body["release_source"]), (200, ""))

    def test_state_reports_mode(self):
        code, body, _ = self.request("/api/state")
        self.assertEqual((code, body["mode"]), (200, "player"))  # no recomp clone set
        clone = Path(self._tmp.name) / "recomp"
        (clone / ".git").mkdir(parents=True)
        code, _, _ = self.request("/api/settings", {"recomp": str(clone)})
        self.assertEqual(code, 200)
        code, body, _ = self.request("/api/state")
        self.assertEqual((code, body["mode"]), (200, "dev"))

    def test_settings_refused_while_busy(self):
        self.assertTrue(self.app.session.claim())
        code, body, _ = self.request("/api/settings", {"packages_port": 10011})
        self.assertEqual(code, 409)
        self.assertIn("applying", body["error"])
        self.assertFalse(self.settings_path.exists())
        self.assertEqual(self.app.settings.packages_port, 10010)

    def test_settings_rejects_bad_input(self):
        for bad in ({"nope": 1}, {"port": "8645"}, {"port": True}, {"port": 70000},
                    {"always_combined_exe": 1}, {"profile_override": 5}, {"game": None},
                    {"runtime_dir": None}, {"release_source": None}, {"setup": ""}, [1]):
            code, _, _ = self.request("/api/settings", bad)
            self.assertEqual(code, 400, bad)
        self.assertFalse(self.settings_path.exists())
        code, body, _ = self.request("/api/settings", {"profile_override": r"D:\p"})
        self.assertEqual((code, body["profile_override"]), (200, r"D:\p"))
        code, body, _ = self.request("/api/settings", {"profile_override": None})
        self.assertEqual((code, body["profile_override"]), (200, None))

    def test_play_starts_with_selection(self):
        with mock.patch("app.launcher.start") as start:
            start.return_value = threading.Thread(target=lambda: None)
            start.return_value.start()
            code, body, _ = self.request("/api/play", {})
        self.assertEqual(code, 202)
        self.assertEqual(set(body), {"status", "message"})
        selected, settings, session = start.call_args.args
        self.assertEqual(set(selected), {"alpha", "beta"})
        self.assertIs(session, self.app.session)

    def test_play_refreshes_installed_after_apply(self):
        from app import applier
        with mock.patch("app.launcher.start") as start:
            start.return_value = threading.Thread(target=lambda: None)
            start.return_value.start()
            self.request("/api/play", {})
        on_applied = start.call_args.kwargs["on_applied"]
        applier.is_installed.return_value = False
        on_applied()
        for _ in range(100):
            if self.request("/api/state")[1]["mods"][0]["installed"] is False:
                break
            time.sleep(0.05)
        self.assertIs(self.request("/api/state")[1]["mods"][0]["installed"], False)

    def test_older_refresh_never_overwrites_a_newer_one(self):
        from app import applier
        release, first_running = threading.Event(), threading.Event()

        def slow_then_fast(mod, settings, profile=None):
            if not first_running.is_set():
                first_running.set()
                release.wait(10)
                return True  # what the slow startup check saw (before the apply)
            return False

        applier.is_installed.side_effect = slow_then_fast
        slow = threading.Thread(target=self.app.refresh_installed)
        slow.start()
        self.assertTrue(first_running.wait(5))
        fast = threading.Thread(target=self.app.refresh_installed)  # started later
        fast.start()
        fast.join(3)
        self.assertFalse(fast.is_alive(), "a refresh must not queue behind a slow one")
        self.assertIs(self.request("/api/state")[1]["mods"][0]["installed"], False)
        release.set()
        slow.join(10)
        self.assertIs(self.request("/api/state")[1]["mods"][0]["installed"], False)

    def test_play_refused_while_busy(self):
        self.assertTrue(self.app.session.claim())
        with mock.patch("app.launcher._play") as inner:
            code, body, _ = self.request("/api/play", {})
        self.assertEqual(code, 409)
        self.assertIn("already", body["error"])
        inner.assert_not_called()

    def test_build_runs_runtime_branches(self):
        self._dev_mode()
        done = threading.Event()
        calls = []

        def fake_build(branches, settings, log, optional=frozenset()):
            calls.append((branches, optional))
            log("compiling ...")
            done.set()

        with mock.patch("app.builder.build", side_effect=fake_build):
            code, body, _ = self.request("/api/build", {})
            self.assertEqual(code, 202)
            self.assertTrue(done.wait(5))
            for _ in range(50):
                if self.app.session.status == "idle":
                    break
                time.sleep(0.05)
        self.assertEqual(calls, [(["br/alpha", "br/beta"], frozenset())])
        self.assertEqual(self.app.session.status, "idle")
        self.assertIn("compiling ...", self.app.session.snapshot()["log"])

    def test_build_in_player_mode_passes_no_branches(self):
        done = threading.Event()
        calls = []

        def fake_build(branches, settings, log, optional=frozenset()):
            calls.append((branches, optional))
            done.set()

        with mock.patch("app.builder.build", side_effect=fake_build):
            code, _, _ = self.request("/api/build", {})
            self.assertEqual(code, 202)
            self.assertTrue(done.wait(5))
        self.assertEqual(calls, [([], frozenset())])

    def test_build_passes_the_off_mods_branches_as_optional(self):
        self._dev_mode()
        self.assertEqual(self.request("/api/select", {"id": "alpha", "on": False})[0], 200)
        done = threading.Event()
        calls = []

        def fake_build(branches, settings, log, optional=frozenset()):
            calls.append((branches, optional))
            done.set()

        with mock.patch("app.builder.build", side_effect=fake_build):
            code, _, _ = self.request("/api/build", {})
            self.assertEqual(code, 202)
            self.assertTrue(done.wait(5))
        self.assertEqual(calls, [(["br/alpha", "br/beta"], frozenset({"br/alpha"}))])

    def test_state_carries_left_out(self):
        self._dev_mode()
        self.settings.build_out.mkdir(parents=True, exist_ok=True)
        left = {"br/beta": {"head": "a" * 40, "files": ["runtime/mlb/boot.c"], "mod": "beta"}}
        (self.settings.build_out / "build-info.json").write_text(json.dumps(
            {"built_from": {}, "exe": "x", "left_out": left}), encoding="utf-8")
        with mock.patch("app.builder.state", REAL_BUILD_STATE), \
                mock.patch("app.builder.heads", side_effect=lambda b, s, missing_ok=(): {k: "a" * 40 for k in b}):
            _, body, _ = self.request("/api/state")
        self.assertEqual(body["build"]["left_out"], left)

    def test_build_failure_shows_in_session(self):
        with mock.patch("app.builder.build", side_effect=builder.BuildFailed("conflicts in: a.c")):
            self.request("/api/build", {})
            for _ in range(50):
                if self.app.session.status == "error":
                    break
                time.sleep(0.05)
        self.assertEqual(self.app.session.status, "error")
        self.assertIn("conflicts", self.app.session.message)

    def test_build_refused_while_busy(self):
        self.assertTrue(self.app.session.claim())
        with mock.patch("app.builder.build") as build:
            code, _, _ = self.request("/api/build", {})
        self.assertEqual(code, 409)
        build.assert_not_called()

    def raw_post(self, path, headers, body=b""):
        conn = http.client.HTTPConnection("127.0.0.1", self.httpd.server_address[1], timeout=10)
        self.addCleanup(conn.close)
        conn.putrequest("POST", path, skip_accept_encoding=True)
        for key, value in headers.items():
            conn.putheader(key, value)
        conn.endheaders(body)
        resp = conn.getresponse()
        return resp.status

    def _refused_with_body(self, headers, size):
        """POST the head, then (late) `size` body bytes, then read the reply. A server
        that answers before the body came and closes gets the body on a closed socket;
        Windows then resets the connection and the reply is lost (WinError 10053/10054)."""
        import socket
        port = self.httpd.server_address[1]
        head = {"Host": f"127.0.0.1:{port}", "Content-Type": "application/json",
                "Content-Length": str(size)}
        head.update(headers)
        request = ("POST /api/select HTTP/1.1\r\n"
                   + "".join(f"{k}: {v}\r\n" for k, v in head.items()) + "\r\n").encode()
        with socket.create_connection(("127.0.0.1", port), timeout=10) as sock:
            sock.sendall(request)  # urllib, too, sends the head and the body apart
            time.sleep(0.3)
            sock.sendall(b" " * size)
            time.sleep(0.3)
            reply = b""
            while b"\r\n" not in reply:
                chunk = sock.recv(4096)
                if not chunk:
                    break
                reply += chunk
        return int(reply.split(b" ", 2)[1])

    def test_refusal_reads_the_body_first(self):
        for _ in range(3):
            self.assertEqual(self._refused_with_body({"Origin": "http://evil.example"}, 60000), 403)
            self.assertEqual(self._refused_with_body({"Content-Type": "text/plain"}, 60000), 415)

    def test_foreign_host_refused(self):
        evil = {"Host": "evil.example:%d" % self.httpd.server_address[1]}
        code, _, _ = self.request("/api/state", headers=evil)
        self.assertEqual(code, 403)
        code, _, _ = self.request("/api/play", {}, headers=evil)
        self.assertEqual(code, 403)
        code, _, _ = self.request("/api/state", headers={"Host": "127.0.0.1:1"})
        self.assertEqual(code, 403)
        code, _, _ = self.request(
            "/api/state", headers={"Host": "localhost:%d" % self.httpd.server_address[1]})
        self.assertEqual(code, 200)

    def test_foreign_origin_refused(self):
        with mock.patch("app.launcher.start") as start:
            for origin in ("http://evil.example", "null", "http://127.0.0.1:1"):
                code, _, _ = self.request("/api/play", {}, headers={"Origin": origin})
                self.assertEqual(code, 403, origin)
            start.assert_not_called()
        code, _, _ = self.request("/api/select", {"id": "beta", "on": False},
                                  headers={"Origin": self.base})
        self.assertEqual(code, 200)

    def test_post_requires_json_content_type(self):
        code, _, _ = self.request("/api/settings", {"mods": r"\\attacker\share"},
                                  headers={"Content-Type": "text/plain"})
        self.assertEqual(code, 415)
        self.assertFalse(self.settings_path.exists())
        self.assertEqual(self.app.settings.mods, self.settings.mods)

    def test_body_length_checked(self):
        port = self.httpd.server_address[1]
        base = {"Host": f"127.0.0.1:{port}", "Content-Type": "application/json"}
        self.assertEqual(self.raw_post("/api/select", dict(base, **{"Content-Length": "999999999"})), 413)
        self.assertEqual(self.raw_post("/api/select", dict(base, **{"Content-Length": "-1"})), 400)
        self.assertEqual(self.raw_post("/api/select", dict(base, **{"Content-Length": "abc"})), 400)

    def test_quit_refused_while_busy(self):
        self.assertTrue(self.app.session.claim())
        code, body, _ = self.request("/api/quit", {})
        self.assertEqual(code, 409)
        self.assertIn("applying", body["error"])
        self.assertFalse(self.app.quit.is_set())
        self.assertEqual(self.request("/api/state")[0], 200)

    def test_quit_stops_the_server(self):
        with mock.patch("app.launcher.shutdown") as shutdown:
            code, _, _ = self.request("/api/quit", {})
            self.assertEqual(code, 200)
            self.assertTrue(self.app.quit.wait(5))
            for _ in range(50):
                if shutdown.called:
                    break
                time.sleep(0.05)
        shutdown.assert_called_once_with(self.app.session)
        with self.assertRaises(OSError):
            urllib.request.urlopen(self.base + "/api/state", timeout=3)

    def test_unknown_api_is_404(self):
        code, _, _ = self.request("/api/nope")
        self.assertEqual(code, 404)

    # --- the mod picker: release catalog, get mods, remove a mod ----------------------------
    def _release(self, release="2026.11.2"):
        """A local-folder release in Settings > Release source: alpha (also on this PC, from
        an older release) and delta (not here). Returns its index."""
        folder = Path(self._tmp.name) / "release"
        folder.mkdir(exist_ok=True)
        card = {"tagline": "Pitch it", "highlights": [["Grip", "new"]], "note": ""}
        sections = [{"title": "Pitches", "blocks": [{"bullet": "**18Ks** a game", "sub": []}]}]
        entry = {"file": "x.zip", "sha256": "0" * 64, "size": 4_200_000}
        index = {"release": release, "fastball": "0.2.0+74a6525", "runtime": dict(entry),
                 "mods": [dict(entry, id="alpha", name="Alpha", version=release,
                               description="a", art="ART_A", card=card, features=sections,
                               parts=["files", "runtime", "<b>x</b>"]),
                          dict(entry, id="delta", name="Delta", version=release,
                               description="d", card={}, features=[], parts=["patches"],
                               size=900)]}
        (folder / "index.json").write_text(json.dumps(index), encoding="utf-8")
        self.app.settings.release_source = str(folder)
        return index

    def _downloaded(self, records):
        self.state.mkdir(parents=True, exist_ok=True)
        (self.state / "installed.json").write_text(json.dumps(records), encoding="utf-8")

    def _wait_idle(self):
        for _ in range(250):
            if self.app.session.status not in launcher.BUSY:
                return
            time.sleep(0.02)
        self.fail(f"still {self.app.session.status}")

    def test_catalog_lists_release_mods_and_installed(self):
        self._release()
        self._downloaded({"alpha": "2026.11.1"})
        code, body, _ = self.request("/api/catalog")
        self.assertEqual(code, 200, body)
        self.assertEqual(body["release"], "2026.11.2")
        alpha, delta = body["mods"]
        self.assertEqual(alpha, {
            "id": "alpha", "name": "Alpha", "version": "2026.11.2", "description": "a",
            "art_url": "/art/ART_A", "size": 4_200_000, "parts": ["files", "runtime"],
            "card_text": {"tagline": "Pitch it", "highlights": [["Grip", "new"]], "note": ""},
            "features": [{"title": "Pitches",
                          "blocks": [{"bullet": "**18Ks** a game", "sub": []}]}],
            "installed": True, "installed_release": "2026.11.1", "update": True, "on": True,
            "own_version": None, "local_version": None})
        self.assertEqual((delta["installed"], delta["update"], delta["installed_release"]),
                         (False, False, None))
        self.assertEqual((delta["card_text"], delta["features"], delta["art_url"], delta["size"]),
                         (None, None, None, 900))

    def _write_index(self, index):
        (Path(self.app.settings.release_source) / "index.json").write_text(
            json.dumps(index), encoding="utf-8")

    def test_state_carries_each_mod_version(self):
        manifest = dict(ALPHA, version="5")
        (self.settings.mods / "alpha" / "mod.json").write_text(json.dumps(manifest), encoding="utf-8")
        code, body, _ = self.request("/api/state")
        self.assertEqual(code, 200, body)
        self.assertEqual({m["id"]: m["version"] for m in body["mods"]}, {"alpha": "5", "beta": None})

    def test_catalog_tells_a_mod_version_from_the_release_tag(self):
        """index.json's version is the mod's own (package.py) or, for a mod without one and for
        older releases, the release tag: only the first is the mod's version."""
        index = self._release()
        index["mods"][0]["version"] = "6"   # alpha: its own version; delta keeps the release tag
        self._write_index(index)
        manifest = dict(ALPHA, version="5")
        (self.settings.mods / "alpha" / "mod.json").write_text(json.dumps(manifest), encoding="utf-8")
        self._downloaded({"alpha": "2026.11.1"})
        code, body, _ = self.request("/api/catalog")
        self.assertEqual(code, 200, body)
        alpha, delta = body["mods"]
        self.assertEqual((alpha["version"], alpha["own_version"], alpha["local_version"], alpha["update"]),
                         ("6", "6", "5", True))
        self.assertEqual((delta["version"], delta["own_version"], delta["local_version"]),
                         ("2026.11.2", None, None))

    def test_catalog_drops_a_version_of_the_wrong_shape(self):
        index = self._release()
        for bad in (6, "x" * 17, "", ["6"]):
            with self.subTest(bad=bad):
                index["mods"][0]["version"] = bad
                self._write_index(index)
                code, body, _ = self.request("/api/catalog")
                self.assertEqual(code, 200, body)
                self.assertEqual((body["mods"][0]["version"], body["mods"][0]["own_version"]), ("", None))

    def test_catalog_drops_card_text_and_features_of_the_wrong_shape(self):
        index = self._release()
        index["mods"][0]["card"] = {"tagline": 5}
        index["mods"][0]["features"] = [{"title": "x", "blocks": [{"html": "<b>"}]}]
        index["mods"][0]["art"] = "../secret"
        (Path(self.app.settings.release_source) / "index.json").write_text(
            json.dumps(index), encoding="utf-8")
        code, body, _ = self.request("/api/catalog")
        self.assertEqual(code, 200, body)
        alpha = body["mods"][0]
        self.assertEqual((alpha["card_text"], alpha["features"], alpha["art_url"]),
                         (None, None, None))

    def test_a_retired_mod_is_not_offered_nor_downloaded(self):
        index = self._release()
        index["mods"].append(dict(index["mods"][0], id="all-equipment", name="All Equipment"))
        self._write_index(index)
        code, body, _ = self.request("/api/catalog")
        self.assertEqual(code, 200)
        self.assertNotIn("all-equipment", [m["id"] for m in body["mods"]])
        for ids in (["all-equipment"], ["alpha", "all-equipment"]):
            code, body, _ = self.request("/api/get-mods", {"ids": ids})
            self.assertEqual((code, body), (400, {"error": "That mod is part of the manager now: see SETTINGS > "
                                                           "OFFLINE EXTRAS."}))

    def test_updating_the_mods_does_not_take_a_retired_mod_out(self):
        # its uninstall step would lock the equipment again
        folder = self.settings.mods / "all-equipment"
        folder.mkdir()
        (folder / "mod.json").write_text(json.dumps(dict(ALPHA, name="All Equipment")), encoding="utf-8")
        self._downloaded({"all-equipment": "2026.11.1"})
        with mock.patch("app.applier.apply") as apply:
            self.app._take_out_before_update({"release": "2026.11.2"}, self.settings, lambda line: None)
        apply.assert_not_called()

    def test_a_retired_mod_has_no_row_and_keeps_its_line(self):
        """Its folder may still be there (a game or a download was in the way): it is in no list, and whether it was on
        stays on file until extras.take_over() has read it."""
        folder = self.settings.mods / "all-equipment"
        folder.mkdir()
        (folder / "mod.json").write_text(json.dumps(dict(ALPHA, name="All Equipment")), encoding="utf-8")
        for body in ({"on": False}, {"on": True}):
            config.write_json_atomic(self.settings.state / "selection.json", ["all-equipment"])
            self.app.library_all(body)
            self.assertIn("all-equipment", json.loads((self.settings.state / "selection.json").read_text("utf-8")))
        state = self.request("/api/state")[1]
        self.assertNotIn("all-equipment", [m["id"] for m in state["mods"]])
        self.assertNotIn("all-equipment", state["selected"])
        self.assertEqual(self.request("/api/select", {"id": "all-equipment", "on": True})[0], 400)

    def test_catalog_error_is_plain(self):
        self.app.settings.release_source = str(Path(self._tmp.name) / "no-such-release")
        code, body, _ = self.request("/api/catalog")
        self.assertEqual(code, 502)
        self.assertIn("list of mods", body["error"])

    def test_get_mods_is_refused_while_busy(self):
        self._release()
        self.assertTrue(self.app.session.claim())
        with mock.patch("app.releases.install") as install:
            code, body, _ = self.request("/api/get-mods", {"ids": ["delta"]})
        self.assertEqual(code, 409)
        self.assertIn("wait", body["error"])
        install.assert_not_called()

    def test_get_mods_is_refused_while_the_game_runs(self):
        self._release()
        game = [{"pid": 4242, "exe": str(self.game / "mlb.exe")}]
        with mock.patch("app.releases.install") as install, \
                mock.patch("app.procs.running_games", return_value=game):
            code, body, _ = self.request("/api/get-mods", {"ids": ["delta"]})
        self.assertEqual(code, 409)
        self.assertIn("4242", body["error"])
        install.assert_not_called()
        self.assertEqual(self.app.session.status, "idle")

    def test_get_mods_checks_its_body(self):
        for bad in ({}, {"ids": "delta"}, {"ids": [5]}, [1]):
            code, _, _ = self.request("/api/get-mods", bad)
            self.assertEqual(code, 400, bad)

    def test_get_mods_installs_through_releases(self):
        index = self._release()
        calls = []

        def install(ids, got_index, settings, log):
            calls.append((ids, got_index, settings))
            log("Installed release 2026.11.2: Delta.")

        with mock.patch("app.releases.install", side_effect=install), \
                mock.patch("app.applier.apply") as apply:
            code, body, _ = self.request("/api/get-mods", {"ids": ["delta"]})
            self.assertEqual(code, 202, body)
            self._wait_idle()
        self.assertEqual(calls, [(["delta"], index, self.app.settings)])
        apply.assert_not_called()  # alpha was not downloaded, so it is not being updated
        snap = self.app.session.snapshot()
        self.assertEqual(snap["status"], "idle", snap)
        self.assertIn("Delta", snap["message"])
        self.assertIn("Installed release 2026.11.2: Delta.", snap["log"])

    def test_get_mods_takes_out_an_installed_mod_before_updating_it(self):
        self._release()
        self._downloaded({"alpha": "2026.11.1"})
        order = []
        with mock.patch("app.releases.install", side_effect=lambda *a: order.append("install")), \
                mock.patch("app.applier.apply",
                           side_effect=lambda steps, *a, **kw: order.append(steps)):
            code, _, _ = self.request("/api/get-mods", {"ids": ["delta"]})
            self.assertEqual(code, 202)
            self._wait_idle()
        self.assertEqual(order, [[("uninstall", "alpha")], "install"])
        self.assertEqual(self.app.session.status, "idle")

    def test_get_mods_leaves_a_current_mod_alone(self):
        self._release()
        self._downloaded({"alpha": "2026.11.2"})
        with mock.patch("app.releases.install"), mock.patch("app.applier.apply") as apply:
            self.request("/api/get-mods", {"ids": ["delta"]})
            self._wait_idle()
        apply.assert_not_called()

    def test_get_mods_stops_when_the_uninstall_fails(self):
        from app import applier
        self._release()
        self._downloaded({"alpha": "2026.11.1"})
        with mock.patch("app.releases.install") as install, \
                mock.patch("app.applier.apply",
                           side_effect=applier.StepFailed("alpha", "boom")):
            self.request("/api/get-mods", {"ids": ["delta"]})
            self._wait_idle()
        install.assert_not_called()
        snap = self.app.session.snapshot()
        self.assertEqual(snap["status"], "error")
        self.assertIn("Alpha", snap["message"])
        self.assertIn("nothing was downloaded", snap["message"])

    def test_get_mods_shows_a_release_error_plainly(self):
        from app import releases
        self._release()
        with mock.patch("app.releases.install",
                        side_effect=releases.ReleaseError("x.zip is damaged; try again.")):
            self.request("/api/get-mods", {"ids": ["delta"]})
            self._wait_idle()
        snap = self.app.session.snapshot()
        self.assertEqual((snap["status"], snap["message"]),
                         ("error", "x.zip is damaged; try again."))

    def test_get_mods_switches_the_new_mods_on(self):
        self._release()
        self.assertEqual(self.request("/api/select", {"id": "beta", "on": False})[0], 200)
        with mock.patch("app.releases.install"):
            self.request("/api/get-mods", {"ids": ["delta"]})
            self._wait_idle()
        saved = json.loads((self.state / "selection.json").read_text(encoding="utf-8"))
        self.assertIn("delta", saved)
        self.assertNotIn("beta", saved)

    def test_get_and_remove_refresh_the_installed_status(self):
        self._release()
        self._downloaded({"beta": "2026.11.2"})
        self.assertEqual(self.request("/api/select", {"id": "beta", "on": False})[0], 200)
        ended = threading.Event()  # set by the refresh, the job thread's last act (after the session goes idle)
        with mock.patch("app.releases.install"), mock.patch("app.releases.remove"), \
                mock.patch.object(self.app, "refresh_in_background", side_effect=ended.set) as refresh:
            self.request("/api/get-mods", {"ids": ["delta"]})
            self.assertTrue(ended.wait(10), "the download job never ended")
            self._wait_idle()
            self.assertEqual(refresh.call_count, 1)
            ended.clear()
            self.request("/api/remove-mod", {"id": "beta"})
            self.assertTrue(ended.wait(10), "the removal job never ended")
            self._wait_idle()
            self.assertEqual(refresh.call_count, 2)

    def test_remove_mod_route(self):
        self._downloaded({"beta": "2026.11.2"})
        self.assertEqual(self.request("/api/select", {"id": "beta", "on": False})[0], 200)
        with mock.patch("app.releases.remove") as remove:
            code, body, _ = self.request("/api/remove-mod", {"id": "beta"})
            self.assertEqual(code, 202, body)
            self._wait_idle()
        self.assertEqual(remove.call_args.args[:2], ("beta", self.app.settings))
        self.assertEqual(self.app.session.status, "idle")
        self.assertIn("Beta", self.app.session.message)
        for bad in ({}, {"id": 5}, [1]):
            self.assertEqual(self.request("/api/remove-mod", bad)[0], 400, bad)

    def test_remove_mod_takes_its_files_out_first(self):
        from app import applier
        self._downloaded({"alpha": "2026.11.2"})
        self.assertEqual(self.request("/api/select", {"id": "alpha", "on": False})[0], 200)
        order = []
        with mock.patch("app.releases.remove", side_effect=lambda *a: order.append("remove")), \
                mock.patch("app.applier.apply",
                           side_effect=lambda steps, *a, **kw: order.append(steps)):
            self.request("/api/remove-mod", {"id": "alpha"})
            self._wait_idle()
            self.assertEqual(order, [[("uninstall", "alpha")], "remove"])
            applier.is_installed.return_value = False
            order.clear()
            self.request("/api/remove-mod", {"id": "alpha"})
            self._wait_idle()
        self.assertEqual(order, ["remove"])

    def test_remove_mod_refuses_a_mod_that_is_on(self):
        self._downloaded({"alpha": "2026.11.2"})
        with mock.patch("app.releases.remove") as remove, \
                mock.patch("app.applier.apply") as apply:
            self.request("/api/remove-mod", {"id": "alpha"})
            self._wait_idle()
        remove.assert_not_called()
        apply.assert_not_called()
        snap = self.app.session.snapshot()
        self.assertEqual(snap["status"], "error")
        self.assertIn("turn it off first", snap["message"])

    def test_remove_mod_is_refused_while_busy(self):
        self.assertTrue(self.app.session.claim())
        with mock.patch("app.releases.remove") as remove:
            code, body, _ = self.request("/api/remove-mod", {"id": "beta"})
        self.assertEqual(code, 409)
        self.assertIn("wait", body["error"])
        remove.assert_not_called()

    def test_state_with_no_mods_folder_is_no_mods(self):
        self.app.settings.mods = Path(self._tmp.name) / "not-yet"
        code, body, _ = self.request("/api/state")
        self.assertEqual((code, body["mods"], body.get("error")), (200, [], None))

    # --- a newer release on GitHub ----------------------------------------------------------
    INFO = {"repo": "owner/name", "tag": "2026.11.2", "fastball": "0.2.0+74a6525"}
    NEWER = {"release": "2026.11.3", "fastball": "0.2.0+74a6525", "fastball_changed": False,
             "page": "https://github.com/owner/name/releases/tag/2026.11.3"}

    def check(self, answer):
        """App.check_newer with release.json present and newer_release answering `answer`: a dict
        or None (a good check), or "fail" (it hands back the `last` it was given)."""
        def newer_release(settings, info, last, seen):
            self.calls.append(last)
            return last if answer == "fail" else answer
        with mock.patch("app.releases.release_info", return_value=self.INFO), \
                mock.patch("app.releases.newer_release", side_effect=newer_release), \
                mock.patch("app.server.time.monotonic", side_effect=lambda: self.now):
            self.app.check_newer()

    def newer_shown(self):
        return self.request("/api/state")[1]["newer_release"]

    def test_state_carries_newer_release(self):
        self.calls, self.now = [], 1000.0
        self.assertEqual(self.newer_shown(), None)
        self.check(self.NEWER)
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(self.newer_shown(), self.NEWER)

    def test_a_dev_copy_never_checks_and_clears_the_line(self):
        recomp = Path(self._tmp.name) / "fastball"
        (recomp / ".git").mkdir(parents=True)
        for label, info, settings in (("no release.json", None, {}),
                                      ("a Fastball source clone", self.INFO, {"recomp": recomp}),
                                      ("a Release source of its own", self.INFO,
                                       {"release_source": r"C:\releases\test"})):
            with self.subTest(label):
                self.app._newer = dict(self.NEWER)
                self.app.settings = dataclasses.replace(self.settings, **settings)
                with mock.patch("app.releases.release_info", return_value=info), \
                        mock.patch("app.releases.newer_release") as newer:
                    self.app.check_newer()
                    self.app.check_newer()
                newer.assert_not_called()
                self.assertIsNone(self.newer_shown())

    def test_the_check_runs_at_most_once_an_hour(self):
        self.calls, self.now = [], 1000.0
        self.check(self.NEWER)
        self.now += 3599
        self.check(self.NEWER)
        self.assertEqual(len(self.calls), 1)
        self.now += 2
        self.check(None)   # a good check that finds nothing newer clears the line
        self.assertEqual(len(self.calls), 2)
        self.assertIsNone(self.newer_shown())

    def test_a_failed_check_keeps_the_line_and_retries_after_five_minutes(self):
        self.calls, self.now = [], 1000.0
        self.check(self.NEWER)
        self.now += 3601
        self.check("fail")   # offline: it is handed the last good answer, so the line stays
        self.assertEqual(len(self.calls), 2)
        self.assertEqual(self.newer_shown(), self.NEWER)
        self.now += 299
        self.check("fail")
        self.assertEqual(len(self.calls), 2)
        self.now += 2
        self.check(None)
        self.assertEqual(len(self.calls), 3)
        self.assertIsNone(self.newer_shown())
        self.now += 301   # after a good check the hour holds again
        self.check(self.NEWER)
        self.assertEqual(len(self.calls), 3)

    def test_a_failed_startup_check_lets_get_mods_retry_soon(self):
        self.calls, self.now = [], 1000.0
        self.check("fail")
        self.now += 301
        self.check(self.NEWER)
        self.assertEqual(len(self.calls), 2)
        self.assertEqual(self.newer_shown(), self.NEWER)

    def test_changing_release_source_or_recomp_clears_the_line(self):
        recomp = Path(self._tmp.name) / "fastball"
        (recomp / ".git").mkdir(parents=True)
        for key, value in (("release_source", r"C:\releases\test"), ("recomp", str(recomp))):
            with self.subTest(key):
                self.app._newer, self.app._newer_at = dict(self.NEWER), 1000.0
                code, body, _ = self.request("/api/settings", {key: value})
                self.assertEqual(code, 200, body)
                self.assertIsNone(self.newer_shown())
                self.assertIsNone(self.app._newer_at)   # switching back checks again at once
        self.app._newer = dict(self.NEWER)
        code, body, _ = self.request("/api/settings", {"packages_port": 10011})
        self.assertEqual(code, 200, body)
        self.assertEqual(self.app._newer, self.NEWER)   # other settings leave it alone

    def paused_check(self, change: dict, answer: str) -> None:
        """App.check_newer paused mid-fetch while Settings get `change`, then let finish with
        `answer` ("found": NEWER, "failed": the `last` it was given)."""
        self.app.settings = self.settings   # the default source
        self.app._newer, self.app._newer_at = None, None
        self.app._newer_wait = server.NEWER_EVERY
        fetching, go = threading.Event(), threading.Event()

        def newer_release(settings, info, last, seen):
            fetching.set()
            go.wait(10)
            return self.NEWER if answer == "found" else last

        with mock.patch("app.releases.release_info", return_value=self.INFO), \
                mock.patch("app.releases.newer_release", side_effect=newer_release):
            check = threading.Thread(target=self.app.check_newer)
            check.start()
            self.assertTrue(fetching.wait(10))   # paused mid-fetch
            code, body, _ = self.request("/api/settings", change)
            self.assertEqual(code, 200, body)
            go.set()
            check.join(10)
        self.assertFalse(check.is_alive())

    def test_a_check_that_ends_after_a_settings_change_is_dropped(self):
        """A check fetched under the old settings must not bring the line back after Settings
        switched to a Release source of its own while it was under way."""
        for answer in ("found", "failed"):
            with self.subTest(answer):
                self.paused_check({"release_source": r"C:\releases\test"}, answer)
                self.assertIsNone(self.app._newer)
                self.assertIsNone(self.app._newer_at)          # the change's fresh start stands
                self.assertEqual(self.app._newer_wait, server.NEWER_EVERY)

    def test_a_check_survives_a_settings_change_that_does_not_matter_to_it(self):
        """Changing another setting (a port, the game folder) mid-fetch keeps the check's answer,
        so the line is not missing for an hour after, say, a first-run Settings save."""
        for change in ({"packages_port": 10011}, {"game": str(Path(self._tmp.name) / "Game 2")}):
            with self.subTest(next(iter(change))):
                self.paused_check(change, "found")
                self.assertEqual(self.app._newer, self.NEWER)
                self.assertEqual(self.newer_shown(), self.NEWER)
                self.paused_check(change, "failed")
                self.assertEqual(self.app._newer_wait, server.NEWER_RETRY)   # retried soon, as offline

    def test_the_catalog_starts_a_check(self):
        self._release()
        with mock.patch.object(self.app, "check_newer_in_background") as check:
            code, _, _ = self.request("/api/catalog")
        self.assertEqual(code, 200)
        check.assert_called_once_with()

    def test_open_download_page_opens_the_newer_release(self):
        code, body, _ = self.request("/api/open", {"what": "release-page"})
        self.assertEqual(code, 404, body)
        self.app._newer = dict(self.NEWER)
        with mock.patch("os.startfile", create=True) as startfile:
            code, body, _ = self.request("/api/open", {"what": "release-page"})
        self.assertEqual(code, 200, body)
        startfile.assert_called_once_with(self.NEWER["page"])

    def test_open_page_refuses_anything_but_github(self):
        from app import actions
        for url in ("https://example.com/releases/tag/x", "http://github.com/o/n", r"C:\Windows",
                    "https://github.com.evil.example/o/n", "file:///C:/x", None):
            with self.subTest(url), mock.patch("os.startfile", create=True) as startfile:
                with self.assertRaises(actions.ActionError):
                    actions.open_page(url)
                startfile.assert_not_called()

    # ---- library order, changes, zips, restore, MTSM (Task 8) -------------------------------
    def _layer_mod(self, mod_id, name, data=b"new", rel="CROSS/LIVE/ART_A.WEBP", folder=None, **extra):
        root = self.settings.mods / (folder or mod_id)
        (root / "romfs" / Path(rel).parent).mkdir(parents=True, exist_ok=True)
        (root / "romfs" / rel).write_bytes(data)
        (root / "mod.json").write_text(json.dumps({"name": name, **extra}), encoding="utf-8")

    def _state_mod(self, mod_id, refresh=True):
        body = self.request("/api/state" + ("?refresh=1" if refresh else ""))[1]
        return next(m for m in body["mods"] if m["id"] == mod_id), body

    def test_state_mod_fields_for_the_library(self):
        self._layer_mod("la", "La", data=b"a", author="Ann")
        self._layer_mod("lb", "Lb", data=b"b")
        la, body = self._state_mod("la")
        lb = next(m for m in body["mods"] if m["id"] == "lb")
        self.assertEqual((la["author"], la["kinds"], la["preview"], la["blocked"], la["always_off"]),
                         ("Ann", ["Card Art"], False, None, False))
        self.assertEqual(lb["wins_over"], {"La": 1})
        self.assertEqual(la["wins_over"], {})
        self.assertEqual((la["position"], lb["position"]), (2, 3))
        self.assertTrue(la["pending"])  # switched on, not in the game yet
        alpha = next(m for m in body["mods"] if m["id"] == "alpha")
        self.assertFalse(alpha["pending"])
        self.assertEqual(body["pending_changes"], 2)
        self.assertIsNone(body["mtsm"])

    def test_state_blocked_and_always_off(self):
        folder = self.settings.mods / "_draft"
        (folder / "layouts").mkdir(parents=True)
        (folder / "layouts" / "s.json").write_text(json.dumps(   # a restyle only MTSM's layout engine does
            [{"file": "NSW/UI/GAME/THEME1.NSW", "asset": "Scorebar", "pieces": [{"texture": "esl"}]}]))
        (folder / "mod.json").write_text(json.dumps({"name": "Draft"}), encoding="utf-8")
        draft, _ = self._state_mod("_draft")
        self.assertTrue(draft["always_off"])
        self.assertIn("screen layouts", draft["blocked"])

    def test_state_blocked_and_always_off_mods_are_not_on_without_a_selection_file(self):
        self._layer_mod("_draft", "Draft", data=b"d")   # game files, but a "_" folder
        self._layer_mod("skin", "Skin", data=b"s")
        (self.settings.mods / "skin" / "layouts").mkdir()   # game files plus a part this version cannot use
        (self.settings.mods / "skin" / "layouts" / "s.json").write_text("{not json")
        self.assertFalse((Path(self.settings.state) / "selection.json").exists())
        body = self.request("/api/state?refresh=1")[1]
        on = {m["id"]: m["on"] for m in body["mods"]}
        self.assertFalse(on["_draft"])
        self.assertFalse(on["skin"])
        self.assertTrue(on["alpha"])
        pending = {m["id"]: m["pending"] for m in body["mods"]}
        self.assertFalse(pending["_draft"])
        self.assertFalse(pending["skin"])
        self.assertEqual(body["pending_changes"], sum(pending.values()))

    def test_state_editable_mirrors_mod_info(self):
        self._layer_mod("la", "La")
        self._layer_mod("lb", "Lb")
        (Path(self.settings.state)).mkdir(parents=True, exist_ok=True)
        (Path(self.settings.state) / "installed.json").write_text(json.dumps({"lb": "1.0"}), encoding="utf-8")
        la, body = self._state_mod("la")
        lb = next(m for m in body["mods"] if m["id"] == "lb")
        self.assertTrue(la["editable"])
        self.assertFalse(lb["editable"])
        self.assertEqual(self.request("/api/mods/info", {"id": "lb", "name": "Lb", "author": "",
                                                         "version": "1", "description": ""})[0], 409)

    def test_mod_info_sets_keep_normals(self):
        root = self.settings.mods / "kits"
        uni = root / "textures" / "NSW" / "UNIFORMS" / "AL" / "TOR" / "HOME" / "UNIFORM.TEX"
        uni.mkdir(parents=True)
        (uni / "jersey-color.png").write_bytes(b"png")
        (root / "mod.json").write_text(json.dumps({"name": "Kits"}), encoding="utf-8")
        bats = self.settings.mods / "bats" / "textures" / "NSW" / "OBJECTS" / "BATSKINS.TEX"   # textures, no jersey
        bats.mkdir(parents=True)
        (bats / "skin-color.png").write_bytes(b"png")
        (self.settings.mods / "bats" / "mod.json").write_text(json.dumps({"name": "Bats"}), encoding="utf-8")
        deep = self.settings.mods / "deep" / "textures" / "NSW" / "UNIFORMS" / "NL" / "LAD" / "HOME" / "UNIFORM.TEX"
        (deep / "variant").mkdir(parents=True)                   # a picture in a subfolder of the pack, as Play takes it
        (deep / "variant" / "jersey-color.png").write_bytes(b"png")
        (self.settings.mods / "deep" / "mod.json").write_text(json.dumps({"name": "Deep"}), encoding="utf-8")
        self._layer_mod("la", "La")
        self.assertTrue(self._state_mod("deep")[0]["jerseys"])
        kits, _ = self._state_mod("kits", refresh=False)
        la, _ = self._state_mod("la", refresh=False)
        bat, _ = self._state_mod("bats", refresh=False)
        self.assertEqual((kits["jerseys"], kits["keep_normals"], la["jerseys"], bat["jerseys"]),
                         (True, False, False, False))
        self.assertEqual(self.request("/api/mods/info", {"id": "bats", "name": "Bats", "author": "", "version": "1",
                                                         "description": "", "keep_normals": True})[0], 400)
        info = {"id": "kits", "name": "Kits", "author": "", "version": "1", "description": ""}
        self.assertEqual(self.request("/api/mods/info", dict(info, keep_normals=True))[0], 200)
        self.assertIs(json.loads((root / "mod.json").read_text(encoding="utf-8"))["keep_normals"], True)
        self.assertTrue(self._state_mod("kits")[0]["keep_normals"])
        self.assertEqual(self.request("/api/mods/info", dict(info, keep_normals=False))[0], 200)
        self.assertNotIn("keep_normals", json.loads((root / "mod.json").read_text(encoding="utf-8")))
        self.assertEqual(self.request("/api/mods/info", dict(info, keep_normals="yes"))[0], 400)
        before = (self.settings.mods / "la" / "mod.json").read_bytes()
        code, body, _ = self.request("/api/mods/info", {"id": "la", "name": "La", "author": "", "version": "1",
                                                        "description": "", "keep_normals": True})
        self.assertEqual(code, 400)
        self.assertEqual((self.settings.mods / "la" / "mod.json").read_bytes(), before)

    def test_state_reports_what_mod_the_show_manager_left(self):
        (self.game / "mod-backup").mkdir()
        (self.game / "mod-backup" / "a.bin").write_bytes(b"x")
        _, body = self._state_mod("alpha")
        self.assertEqual(body["mtsm"], {"backups": 1, "exe_swapped": False, "startup_file": False, "mods": 0})

    def test_pending_follows_the_selection_without_a_refresh(self):
        self.request("/api/state?refresh=1")
        self.request("/api/select", {"id": "alpha", "on": False})  # still installed: Play takes it out
        alpha, body = self._state_mod("alpha", refresh=False)
        self.assertTrue(alpha["pending"])
        self.assertEqual(body["pending_changes"], 1)

    def test_changes_say_who_wins_each_file(self):
        self._layer_mod("la", "La", data=b"a")
        self._layer_mod("lb", "Lb", data=b"b")
        code, body, _ = self.request("/api/mods/changes?id=la")
        self.assertEqual((code, body["files"]), (200, [
            {"path": "CROSS/LIVE/ART_A.WEBP", "kind": "Card Art", "wins_over": [],
             "loses_to": ["Lb"], "merged": False}]))
        self.assertEqual([(l["text"], l["title"], l["warn"]) for l in body["lines"]],
                         [("Card Art: 1 file replaced", "CROSS/LIVE/ART_A.WEBP", True)])
        self.assertIsNone(body["note"])
        self.assertEqual(self.request("/api/mods/changes?id=lb")[1]["files"][0]["wins_over"], ["La"])
        alpha = self.request("/api/mods/changes?id=alpha")[1]   # its own installer: never "changes no game files"
        self.assertEqual((alpha["files"], alpha["lines"]), ([], []))
        self.assertEqual(alpha["note"], "Its own installer changes game files when you Play. "
                                        "It also changes the game's code.")
        self.assertEqual(self.request("/api/mods/changes?id=beta")[1]["note"],
                         "This mod changes the game's code, not its files.")
        self.assertEqual(self.request("/api/mods/changes?id=nope")[0], 404)

    def test_preview_serves_the_picture(self):
        self._layer_mod("la", "La")
        (self.settings.mods / "la" / "preview.png").write_bytes(b"\x89PNGdata")
        code, data, headers = self.request("/api/mods/preview?id=la", raw=True)
        self.assertEqual((code, data, headers["Content-Type"]), (200, b"\x89PNGdata", "image/png"))
        self.assertEqual(self.request("/api/mods/preview?id=alpha")[0], 404)
        self.assertEqual(self.request("/api/mods/preview?id=nope")[0], 404)
        self.assertTrue(self._state_mod("la")[0]["preview"])

    def test_library_move(self):
        self._layer_mod("la", "La")
        self._layer_mod("lb", "Lb")
        code, body, _ = self.request("/api/library/move", {"id": "lb", "to": "top"})
        self.assertEqual((code, body["order"]), (200, ["lb", "alpha", "beta", "la"]))
        self.assertEqual(self._state_mod("lb", refresh=False)[0]["position"], 0)
        self.assertEqual(self.request("/api/library/move", {"id": "lb", "to": "sideways"})[0], 400)
        self.assertEqual(self.request("/api/library/move", {"id": "nope", "to": "up"})[0], 400)
        self.assertEqual(self.request("/api/library/move", {"id": 5, "to": "up"})[0], 400)

    def test_library_all_skips_blocked_and_always_off(self):
        self._layer_mod("la", "La", folder="_hidden")
        tex = self.settings.mods / "tex"
        (tex / "layouts").mkdir(parents=True)
        (tex / "layouts" / "s.json").write_text("{not json")   # a part this version cannot use
        (tex / "mod.json").write_text(json.dumps({"name": "Tex"}), encoding="utf-8")
        self.assertEqual(self.request("/api/library/all", {"on": False})[1]["selected"], [])
        code, body, _ = self.request("/api/library/all", {"on": True})
        self.assertEqual((code, body["selected"]), (200, ["alpha", "beta"]))
        self.assertEqual(self.request("/api/library/all", {"on": "yes"})[0], 400)

    def test_new_mod_makes_an_empty_folder(self):
        code, body, _ = self.request("/api/mods/new", {"name": 'My <Cool>: "Mod"?'})
        self.assertEqual((code, body), (200, {"id": "My Cool Mod"}))
        manifest = json.loads((self.settings.mods / "My Cool Mod" / "mod.json").read_text("utf-8"))
        self.assertEqual(manifest, {"name": 'My <Cool>: "Mod"?', "author": "", "version": "1"})
        self.assertEqual(self.request("/api/mods/new", {"name": "My Cool Mod"})[1], {"id": "My Cool Mod (2)"})
        for bad in ("", "   ", "x" * 61, "a\nb", "<>", 7, None):
            with self.subTest(bad):
                self.assertEqual(self.request("/api/mods/new", {"name": bad})[0], 400)

    def test_info_edits_the_manifest(self):
        code, body, _ = self.request("/api/mods/info", {
            "id": "beta", "name": "Beta 2", "author": "Bo", "version": "2", "description": "new"})
        self.assertEqual(code, 200)
        manifest = json.loads((self.settings.mods / "beta" / "mod.json").read_text("utf-8"))
        self.assertEqual((manifest["name"], manifest["author"], manifest["version"],
                          manifest["description"], manifest["needs"]),
                         ("Beta 2", "Bo", "2", "new", ["alpha"]))
        bad = {"id": "beta", "name": "", "author": "", "version": "2", "description": ""}
        self.assertEqual(self.request("/api/mods/info", bad)[0], 400)
        self.assertEqual(self.request("/api/mods/info", dict(bad, name="N", version="x" * 40))[0], 400)
        self.assertEqual(self.request("/api/mods/info", dict(bad, id="nope", name="N"))[0], 400)

    def test_info_refused_for_release_mod(self):
        config.write_json_atomic(self.state / "installed.json", {"beta": "r1"})
        code, body, _ = self.request("/api/mods/info", {
            "id": "beta", "name": "X", "author": "", "version": "1", "description": ""})
        self.assertEqual(code, 409)
        self.assertEqual(json.loads((self.settings.mods / "beta" / "mod.json").read_text("utf-8"))["name"],
                         "Beta")

    def test_info_refused_for_runtime_mod_in_dev_mode_only(self):
        body = {"id": "alpha", "name": "A2", "author": "", "version": "1", "description": ""}
        self.assertEqual(self.request("/api/mods/info", body)[0], 200)  # player mode
        self._dev_mode()
        self.assertEqual(self.request("/api/mods/info", body)[0], 409)

    # uploads, import, export
    def _upload(self, data, headers=None, length=None):
        port = self.httpd.server_address[1]
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
        self.addCleanup(conn.close)
        sent = {"Content-Type": "application/zip", "X-File-Name": "My%20Pack.zip"}
        sent.update(headers or {})
        conn.putrequest("POST", "/api/upload", skip_accept_encoding=True)
        for key, value in sent.items():
            if value is not None:
                conn.putheader(key, value)
        if length is not False:
            conn.putheader("Content-Length", str(len(data) if length is None else length))
        conn.endheaders(data if length is None else b"")
        resp = conn.getresponse()
        return resp.status, json.loads(resp.read() or b"null")

    def _zip_bytes(self, members):
        import io
        import zipfile
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as zf:
            for name, data in members.items():
                zf.writestr(name, data)
        return buf.getvalue()

    def _uploads(self):
        folder = self.state / "uploads"
        return list(folder.iterdir()) if folder.exists() else []

    def test_upload_saves_the_body(self):
        code, body = self._upload(b"PK-bytes")
        self.assertEqual(code, 200)
        self.assertRegex(body["upload"], r"^[0-9a-f]{32}$")
        self.assertEqual((self.state / "uploads" / f"{body['upload']}.zip").read_bytes(), b"PK-bytes")

    def test_upload_refuses_wrong_origin(self):
        code, _ = self._upload(b"x", {"Origin": "http://evil.example"})
        self.assertEqual(code, 403)
        self.assertEqual(self._uploads(), [])

    def test_upload_refuses_too_big(self):
        code, _ = self._upload(b"", length=(1 << 30) + 1)  # the body is never sent, nor read
        self.assertEqual(code, 413)
        self.assertEqual(self._uploads(), [])

    def test_upload_refuses_no_length_and_other_types(self):
        self.assertEqual(self._upload(b"x", length=False)[0], 413)
        self.assertEqual(self._upload(b"x", {"Content-Type": "application/json"})[0], 415)
        self.assertEqual(self._uploads(), [])

    def test_old_uploads_are_removed_on_start(self):
        import os
        old, new = self.state / "uploads" / ("a" * 32 + ".zip"), self.state / "uploads" / ("b" * 32 + ".zip")
        old.parent.mkdir(parents=True)
        old.write_bytes(b"1")
        new.write_bytes(b"2")
        stamp = time.time() - 2 * 86400
        os.utime(old, (stamp, stamp))
        server.App(self.settings, self.settings_path, web=self.web)
        self.assertFalse(old.exists())
        self.assertTrue(new.exists())

    def test_import_unpacks_an_upload_and_deletes_it(self):
        data = self._zip_bytes({"mod.json": json.dumps({"name": "Pack"}), "x.txt": "x"})
        upload = self._upload(data)[1]["upload"]
        code, body, _ = self.request("/api/mods/import", {"upload": upload})
        self.assertEqual((code, body), (200, {"id": "My Pack"}))
        self.assertTrue((self.settings.mods / "My Pack" / "x.txt").is_file())
        self.assertEqual(self._uploads(), [])
        self.assertEqual(self.request("/api/mods/import", {"upload": upload})[0], 404)

    def test_import_of_a_bad_zip_is_plain_and_deletes_the_upload(self):
        upload = self._upload(b"not a zip")[1]["upload"]
        code, body, _ = self.request("/api/mods/import", {"upload": upload})
        self.assertEqual(code, 400)
        self.assertTrue(body["error"])
        self.assertEqual(self._uploads(), [])

    def test_import_takes_only_an_upload_id(self):
        for bad in ("../x", "A" * 32, "a" * 31, 5, None):
            with self.subTest(bad):
                self.assertEqual(self.request("/api/mods/import", {"upload": bad})[0], 400)
        self.assertEqual(self.request("/api/mods/import", {"upload": "c" * 32})[0], 404)

    def test_export_streams_the_zip(self):
        import io
        import zipfile
        code, data, headers = self.request("/api/mods/export?id=beta", raw=True)
        self.assertEqual((code, headers["Content-Type"]), (200, "application/zip"))
        self.assertEqual(headers["Content-Disposition"].split(";")[0], "attachment")
        self.assertIn('filename="beta.zip"', headers["Content-Disposition"])
        self.assertEqual(zipfile.ZipFile(io.BytesIO(data)).namelist(), ["beta/mod.json"])
        self.assertEqual(self.request("/api/mods/export?id=nope")[0], 404)

    def test_save_zip_saves_through_the_manager_not_the_browser(self):
        import zipfile
        with mock.patch.object(server.actions, "show_file") as show:
            code, body, headers = self.request("/api/mods/save-zip", {"id": "beta"})
        self.assertEqual(code, 200)
        self.assertNotIn("Content-Disposition", headers)   # nothing for the browser to download
        target = Path(self.settings.state).parent / "Saved mods" / "beta.zip"
        self.assertEqual(Path(body["path"]), target)
        self.assertEqual(zipfile.ZipFile(target).namelist(), ["beta/mod.json"])
        show.assert_called_once_with(target)
        self.assertFalse(body["replaced"])
        with mock.patch.object(server.actions, "show_file") as show:   # again: replaced in place
            code, body, _ = self.request("/api/mods/save-zip", {"id": "beta"})
        self.assertEqual((code, body["replaced"]), (200, True))
        self.assertEqual(sorted(p.name for p in target.parent.iterdir()), ["beta.zip"])
        self.assertEqual(self.request("/api/mods/save-zip", {"id": "nope"})[0], 404)
        self.assertEqual(self.request("/api/mods/save-zip", {"id": 3})[0], 400)

    def test_save_zip_double_click_gives_one_good_zip(self):
        import zipfile
        results = []
        with mock.patch.object(server.actions, "show_file"):
            threads = [threading.Thread(target=lambda: results.append(
                self.request("/api/mods/save-zip", {"id": "beta"})[0])) for _ in range(4)]
            for t in threads:
                t.start()
            for t in threads:
                t.join()
        self.assertEqual(results, [200] * 4)
        folder = Path(self.settings.state).parent / "Saved mods"
        self.assertEqual(sorted(p.name for p in folder.iterdir()), ["beta.zip"])   # no temp file left
        self.assertIsNone(zipfile.ZipFile(folder / "beta.zip").testzip())

    def test_export_filename_is_ascii_safe(self):
        self._layer_mod("caf", "Cafe", folder="Café (x)")
        code, _, headers = self.request("/api/mods/export?id=" + urllib.request.quote("Café (x)"),
                                        raw=True)
        self.assertEqual(code, 200)
        disposition = headers["Content-Disposition"]
        self.assertIn('filename="Caf_ (x).zip"', disposition)
        disposition.encode("ascii")

    # remove
    def _no_files_in_game(self):
        server.applier.is_installed.return_value = False

    def test_remove_sends_an_off_mod_to_the_recycle_bin(self):
        self._no_files_in_game()
        self.request("/api/select", {"id": "beta", "on": False})
        with mock.patch("app.transfer.to_recycle_bin") as bin_:
            code, body, _ = self.request("/api/mods/remove", {"id": "beta"})
        self.assertEqual((code, body), (200, {"removed": ["beta"]}))
        bin_.assert_called_once_with(self.settings.mods / "beta")

    def test_remove_refuses_a_mod_that_is_on(self):
        self._no_files_in_game()
        with mock.patch("app.transfer.to_recycle_bin") as bin_:
            code, body, _ = self.request("/api/mods/remove", {"id": "beta"})
        self.assertEqual(code, 409)
        self.assertIn("switched on", body["error"])
        bin_.assert_not_called()
        self.assertEqual(self.request("/api/mods/remove", {"id": 5})[0], 400)

    def test_remove_off_keeps_what_cannot_go(self):
        folder = self.settings.mods / "_draft"
        folder.mkdir()
        (folder / "mod.json").write_text(json.dumps({"name": "Draft"}), encoding="utf-8")
        gamma = self.settings.mods / "gamma"
        gamma.mkdir()
        (gamma / "mod.json").write_text(json.dumps({"name": "Gamma", "files": ALPHA["files"]}),
                                        encoding="utf-8")   # a script mod, so its status is asked
        server.applier.is_installed.side_effect = lambda mod, *a, **k: mod.id == "gamma"
        config.write_json_atomic(self.state / "selection.json", ["alpha"])
        with mock.patch("app.transfer.to_recycle_bin") as bin_:
            code, body, _ = self.request("/api/mods/remove-off", {})
        self.assertEqual(code, 200)
        self.assertEqual(body["removed"], ["beta"])
        self.assertEqual(sorted(k["id"] for k in body["kept"]), ["_draft", "gamma"])
        self.assertTrue(all(k["why"] for k in body["kept"]))
        bin_.assert_called_once_with(self.settings.mods / "beta")

    def test_remove_off_keeps_a_mod_whose_record_cannot_be_read(self):
        from app import releases
        gamma = self.settings.mods / "gamma"
        gamma.mkdir()
        (gamma / "mod.json").write_text(json.dumps({"name": "Gamma"}), encoding="utf-8")
        self._no_files_in_game()
        config.write_json_atomic(self.state / "selection.json", ["alpha"])
        real = server.transfer.remove_mod

        def remove(mod_id, settings):
            if mod_id == "gamma":
                raise releases.ReleaseError("The list of downloaded mods is damaged.")
            return real(mod_id, settings)
        with mock.patch("app.transfer.to_recycle_bin") as bin_,                 mock.patch("app.transfer.remove_mod", side_effect=remove):
            code, body, _ = self.request("/api/mods/remove-off", {})
        self.assertEqual(code, 200)
        self.assertEqual(body["removed"], ["beta"])
        self.assertEqual([k["id"] for k in body["kept"]], ["gamma"])
        self.assertIn("damaged", body["kept"][0]["why"])
        self.assertEqual(self.app.session.status, "idle")

    def test_removal_is_refused_while_play_holds_the_session(self):
        self._no_files_in_game()
        config.write_json_atomic(self.state / "selection.json", ["alpha"])
        self.assertTrue(self.app.session.claim())
        with mock.patch("app.transfer.to_recycle_bin") as bin_:
            self.assertEqual(self.request("/api/mods/remove-off", {})[0], 409)
            self.assertEqual(self.request("/api/mods/remove", {"id": "beta"})[0], 409)
        bin_.assert_not_called()

    def test_import_refuses_an_id_with_a_trailing_newline(self):
        self.assertEqual(self.request("/api/mods/import", {"upload": "a" * 32 + chr(10)})[0], 400)

    def test_upload_name_is_never_a_device_name(self):
        self.assertEqual(server.App._zip_name("NUL.zip"), "mod.zip")
        self.assertEqual(server.App._zip_name("My%20Pack.zip"), "My Pack.zip")

    def test_changes_error_is_plain(self):
        self._layer_mod("la", "La")
        with mock.patch("app.layer.targets", side_effect=server.layer.LayerError("broken")):
            code, body, _ = self.request("/api/mods/changes?id=la")
        self.assertEqual(code, 409)
        self.assertNotIn("LayerError", body["error"])

    # restore and MTSM, in the session thread
    def test_restore_switches_file_mods_off_then_puts_originals_back(self):
        calls = []
        with mock.patch("app.launcher.apply_only",
                        side_effect=lambda sel, *a, **k: calls.append(("apply", set(sel)))), \
                mock.patch("app.layer.restore_all",
                           side_effect=lambda *a, **k: calls.append(("restore", len(a)))):
            code, _, _ = self.request("/api/restore", {})
            self.assertEqual(code, 202)
            self._wait_idle()
        self.assertEqual(calls, [("apply", {"beta"}), ("restore", 3)])
        self.assertEqual(self.request("/api/state")[1]["selected"], ["beta"])
        self.assertEqual(self.app.session.status, "idle")

    def test_restore_reports_a_stop_plainly(self):
        with mock.patch("app.launcher.apply_only",
                        side_effect=launcher.PlayStopped("Close the game first.")), \
                mock.patch("app.layer.restore_all") as restore:
            self.assertEqual(self.request("/api/restore", {})[0], 202)
            self._wait_idle()
        restore.assert_not_called()
        self.assertEqual((self.app.session.status, self.app.session.message),
                         ("error", "Close the game first."))

    def test_restore_and_mtsm_are_refused_while_busy(self):
        self.assertTrue(self.app.session.claim())
        for path in ("/api/restore", "/api/mtsm/bring-in", "/api/mtsm/undo"):
            with self.subTest(path), mock.patch("app.launcher.apply_only") as apply_:
                self.assertEqual(self.request(path, {})[0], 409)
                apply_.assert_not_called()

    def test_mtsm_bring_in_and_undo(self):
        with mock.patch("app.mtsm.bring_in", return_value=["x", "y"]) as bring:
            self.assertEqual(self.request("/api/mtsm/bring-in", {})[0], 202)
            self._wait_idle()
        bring.assert_called_once()
        self.assertEqual(self.app.session.status, "idle")
        self.assertIn("2", self.app.session.message)
        with mock.patch("app.mtsm.undo") as undo:
            self.assertEqual(self.request("/api/mtsm/undo", {})[0], 202)
            self._wait_idle()
        undo.assert_called_once()
        self.assertEqual(self.app.session.status, "idle")

    def test_mtsm_error_is_plain(self):
        from app import mtsm
        with mock.patch("app.mtsm.undo", side_effect=mtsm.MtsmError("The game is running.")):
            self.request("/api/mtsm/undo", {})
            self._wait_idle()
        self.assertEqual((self.app.session.status, self.app.session.message),
                         ("error", "The game is running."))

    # CODE MODS -------------------------------------------------------------------------------
    def _coded(self):
        dials = mock.patch("app.codemods.dials_supported", return_value=True)   # a mods runtime with dial words
        dials.start()
        self.addCleanup(dials.stop)
        folder = self.settings.mods / "coded"
        (folder / "code").mkdir(parents=True)
        (folder / "mod.json").write_text(json.dumps({"name": "Coded", "order": 30}), encoding="utf-8")
        (folder / "code" / "a.patch").write_text(
            "#group Hitting\n#: hard: Balls fly further.\n#tag hard: Experimental\nset hard MLB_HARD 0\n"
            "#dial dial 1 0 2 0.5 Power\nset dial MLB_DIAL 0\nsite dial main 0 1 $dial:s1 1\n"
            "set alien MLB_ALIEN 0\nsite alien main 4 1 $nowhere:s1 1\n", encoding="utf-8")

    def test_code_lists_sets(self):
        self._coded()
        code, body, _ = self.request("/api/code")
        self.assertEqual(code, 200, body)
        rows = {r["name"]: r for r in body["sets"]}
        hard = rows["hard"]
        self.assertEqual((hard["mod"], hard["mod_name"], hard["group"], hard["description"], hard["tags"]),
                         ("coded", "Coded", "Hitting", "Balls fly further.", ["Experimental"]))
        self.assertEqual((hard["switch"], hard["on"], hard["problem"]), (False, False, None))
        self.assertEqual(rows["dial"]["problem"], None)   # a declared dial: the runtime reads it (2b)
        self.assertEqual((rows["dial"]["dials"][0]["label"], rows["dial"]["dials"][0]["value"]), ("Power", 1.0))
        self.assertEqual(rows["alien"]["problem"], "mtsm")
        self.assertIn("Mod the Show Manager's own code", rows["alien"]["reason"])
        self.assertIsNone(rows["hard"]["runs"])
        self.assertEqual(body["last_game"], {"values": None, "when": None, "runs": False, "in_progress": False})
        names = [s["name"] for s in body["startup"]["switches"]]
        self.assertIn("NoTips", names)
        self.assertFalse(body["startup"]["pending"])

    def test_code_rows_fall_back_to_the_mod_name(self):
        self._coded()
        manifest = self.settings.mods / "coded" / "mod.json"
        manifest.write_text(json.dumps({"name": "Coded", "order": 30, "description": "Hits fly. They fly far."}),
                            encoding="utf-8")
        rows = {r["name"]: r for r in self.request("/api/code")[1]["sets"]}
        self.assertEqual(rows["hard"]["description"], "Balls fly further.")
        self.assertEqual(rows["dial"]["description"], "")   # no "Part of Coded.": the row says "in Coded" already

    def test_code_rows_readable_and_without_filler(self):
        self._coded()
        folder = self.settings.mods / "plain"
        folder.mkdir()
        (folder / "mod.json").write_text(json.dumps({"name": "Plain", "patches": "patches.txt"}), encoding="utf-8")
        (folder / "patches.txt").write_text("set PITCH_JITTER MLB_JITTER 1\n#: auto_pci: Snaps on.\n"
                                            "set auto_pci MLB_PCI 1\nset numbers MLB_NUMBERS 1\n"
                                            "data numbers main 20 fnv64:0011223344556677 0102\n", encoding="utf-8")
        rows = {r["name"]: r for r in self.request("/api/code")[1]["sets"]}
        jitter = rows["PITCH_JITTER"]
        self.assertEqual((jitter["label"], jitter["description"], jitter["group"], jitter["by_mod"]),
                         ("Pitch jitter", "", "Plain", False))   # under its mod's own heading: no "in Plain"
        self.assertEqual(rows["auto_pci"]["label"], "Auto PCI")
        self.assertEqual(rows["auto_pci"]["description"], "Snaps on.")   # the set's own #: line stays
        self.assertEqual((rows["hard"]["group"], rows["hard"]["by_mod"]), ("Hitting", True))   # another heading
        self.assertIsNone(rows["numbers"]["reason"])   # nothing wrong: no "Changes numbers the game reads" line
        self.assertIn("Mod the Show Manager's own code", rows["alien"]["reason"])

    def test_state_marks_mods_whose_code_mods_cant_run(self):
        with mock.patch("app.builder.state", return_value=dict(BUILD_STATE, code_cant_run=["beta"])):
            mods_ = {m["id"]: m for m in self.request("/api/state")[1]["mods"]}
        self.assertEqual((mods_["alpha"]["code_cant_run"], mods_["beta"]["code_cant_run"]), (False, True))

    def test_code_switch_of_a_set_its_mod_keeps_off(self):
        folder = self.settings.mods / "tried"
        folder.mkdir(parents=True)
        (folder / "mod.json").write_text(json.dumps({"name": "Tried", "patches": "patches.txt", "runtime": {
            "branch": "mod/x", "env_on": {"MLB_DONE": "1", "MLB_TEST": "0"}, "env_off": {}}}), encoding="utf-8")
        (folder / "patches.txt").write_text("set done MLB_DONE 0\nset test MLB_TEST 0\n", encoding="utf-8")
        rows = {r["name"]: (r["switch"], r["kept_off"]) for r in self.request("/api/code")[1]["sets"]
                if r["mod"] == "tried"}
        self.assertEqual(rows, {"done": (True, None), "test": (False, "Tried keeps this off for now.")})
        code, body, _ = self.request("/api/code/switch", {"mod": "tried", "name": "test", "on": True})
        self.assertEqual((code, body["error"]), (409, "Tried keeps this off for now."))

    def test_code_switch_stores_and_refuses_left_out(self):
        self._coded()
        code, body, _ = self.request("/api/code/switch", {"mod": "coded", "name": "hard", "on": True})
        self.assertEqual(code, 200, body)
        rows = {r["name"]: r for r in self.request("/api/code")[1]["sets"]}
        self.assertEqual((rows["hard"]["switch"], rows["hard"]["on"]), (True, True))  # no selection file: all on
        code, body, _ = self.request("/api/code/switch", {"mod": "coded", "name": "alien", "on": True})
        self.assertEqual(code, 400)
        self.assertIn("can't run here", body["error"])
        code, body, _ = self.request("/api/code/switch", {"mod": "coded", "name": "nope", "on": True})
        self.assertEqual(code, 404)

    def test_code_dial_set(self):
        self._coded()
        code, body, _ = self.request("/api/code/dial", {"mod": "coded", "name": "dial", "value": 1.5})
        self.assertEqual((code, body), (200, {"name": "dial", "value": 1.5}))
        code, body, _ = self.request("/api/code/dial", {"mod": "coded", "name": "dial", "value": 7})
        self.assertEqual(body["value"], 2.0)   # kept in its range
        rows = {r["name"]: r for r in self.request("/api/code")[1]["sets"]}
        self.assertEqual(rows["dial"]["dials"][0]["value"], 2.0)

    def test_code_dial_nothing_reads(self):
        self._coded()
        rows = {r["name"]: r for r in self.request("/api/code")[1]["sets"]}
        self.assertFalse(rows["dial"]["dials"][0]["read"])   # its set is someone else's and off: not built
        self.request("/api/code/switch", {"mod": "coded", "name": "dial", "on": True})
        rows = {r["name"]: r for r in self.request("/api/code")[1]["sets"]}
        self.assertTrue(rows["dial"]["dials"][0]["read"])

    def test_code_dial_unknown_refused(self):
        self._coded()
        code, body, _ = self.request("/api/code/dial", {"mod": "coded", "name": "nope", "value": 1})
        self.assertEqual(code, 400)
        self.assertIn("no dial", body["error"])
        code, _, _ = self.request("/api/code/dial", {"mod": "coded", "name": "dial", "value": "1"})
        self.assertEqual(code, 400)
        code, _, _ = self.request("/api/code/dial", {"mod": "coded", "name": "dial", "value": True})
        self.assertEqual(code, 400)

    def test_code_screen_runs_and_last_game(self):
        self._coded()
        out = Path(self.settings.build_out)
        (out / "logs").mkdir(parents=True)
        (out / "codemods-runs.txt").write_text("hard=7\non.hard=1\ndial=0\non.dial=0\nwalkup_light=3\n",
                                               encoding="utf-8")
        (out / "logs" / "mlb.log").write_text("[lm 0] Hit Type: LINE_DRIVE\nAutoHit::m_fPowerMPH\t\t= 99.5f;\n"
                                              "AutoHit::m_fAirDensity\t= 0.075f;\n", encoding="utf-8")
        body = self.request("/api/code")[1]
        rows = {r["name"]: r for r in body["sets"]}
        self.assertEqual((rows["hard"]["runs"], rows["dial"]["runs"], rows["alien"]["runs"]), (7, 0, None))
        self.assertEqual((rows["hard"]["ran_on"], rows["dial"]["ran_on"], rows["alien"]["ran_on"]), (True, False, None))
        self.assertEqual(body["last_game"]["values"]["hardest_hit"], 99.5)
        self.assertTrue(body["last_game"]["runs"])
        self.assertIsInstance(body["last_game"]["when"], int)
        self.assertFalse(body["last_game"]["in_progress"])
        (out / "logs" / "mlb.log").write_text("nothing yet\n", encoding="utf-8")
        self.app.session.set("running", "The game is running (PID 1).")
        body = self.request("/api/code")[1]
        self.assertTrue(body["last_game"]["in_progress"])
        self.assertEqual(body["last_game"]["values"]["hardest_hit"], 99.5)   # the log is not read during a game

    def test_code_sets_sharing_a_word_with_one_that_ran(self):
        # the build runs the first switched-on set of a word: the others on it count nothing, which is no fault
        dials = mock.patch("app.codemods.dials_supported", return_value=True)
        dials.start()
        self.addCleanup(dials.stop)
        folder = self.settings.mods / "fx"
        (folder / "code").mkdir(parents=True)
        (folder / "mod.json").write_text(json.dumps({"name": "Fx", "order": 30}), encoding="utf-8")
        (folder / "code" / "a.patch").write_text(
            "set one MLB_ONE 0\nsite one main 8 1 2\nset two MLB_TWO 0\nsite two main 8 1 2\n"
            "set lone MLB_LONE 0\nsite lone main 12 1 2\n", encoding="utf-8")
        out = Path(self.settings.build_out)
        out.mkdir(parents=True, exist_ok=True)
        (out / "codemods-runs.txt").write_text("one=5\non.one=1\ntwo=0\non.two=1\nlone=0\non.lone=1\n",
                                               encoding="utf-8")
        rows = {r["name"]: r for r in self.request("/api/code")[1]["sets"]}
        self.assertEqual((rows["one"]["shared_ran"], rows["two"]["shared_ran"], rows["lone"]["shared_ran"]),
                         (False, True, False))

    def test_code_writes_refused_while_busy(self):
        self._coded()
        self.app.session.set("building", "Building ...")
        for path, body in (("/api/code/switch", {"mod": "coded", "name": "hard", "on": True}),
                           ("/api/code/add", {"name": "t.patch", "text": "set t MLB_T 1\n"}),
                           ("/api/code/start", {})):
            with self.subTest(path=path):
                code, reply, _ = self.request(path, body)
                self.assertEqual(code, 409, reply)
        self.assertFalse((self.settings.mods / "My Code Mods").exists())

    def test_code_startup_tick_and_unknown_refused(self):
        self.app.settings = dataclasses.replace(self.app.settings, developer_tools=True)
        code, body, _ = self.request("/api/code/startup", {"name": "NoTips", "on": True})
        self.assertEqual(code, 200, body)
        startup = self.request("/api/code")[1]["startup"]
        self.assertTrue(next(s for s in startup["switches"] if s["name"] == "NoTips")["on"])
        self.assertTrue(startup["pending"])
        code, body, _ = self.request("/api/code/startup", {"name": "Format_C", "on": True})
        self.assertEqual(code, 400)

    def test_code_add_patch(self):
        code, body, _ = self.request("/api/code/add", {"name": "theirs.patch", "text": "set t MLB_T 1\n"})
        self.assertEqual(code, 200, body)
        rows = {r["name"]: r for r in self.request("/api/code")[1]["sets"]}
        self.assertEqual(rows["t"]["mod"], "My Code Mods")
        self.assertEqual(rows["t"]["foreign"], "Added from a file. This changes the game's code.")
        code, body, _ = self.request("/api/code/add", {"name": "x.exe", "text": "set t MLB_T 1\n"})
        self.assertEqual(code, 400)

    def test_code_start_own(self):
        with mock.patch("app.actions.open_folder") as opened:
            code, body, _ = self.request("/api/code/start", {})
        self.assertEqual(code, 200, body)
        path = Path(body["path"])
        self.assertTrue(path.is_file())
        opened.assert_called_once_with(path.parent)

    # a mod whose code mods can't run here has no switch: never blocks Play, not in ALL ON, not removed as "off"

    def _cant_run(self, mod_id="oldpack", needs=()):
        folder = self.settings.mods / mod_id
        (folder / "code").mkdir(parents=True)
        (folder / "mod.json").write_text(json.dumps({"name": "Old Pack", "needs": list(needs)}), encoding="utf-8")
        (folder / "code" / "a.patch").write_text("set fly MLB_FLY 0\nsite fly main 0 1 @page:x1\n", encoding="utf-8")

    def test_all_on_leaves_a_cant_run_mod_off(self):
        self._cant_run()
        selected = self.request("/api/library/all", {"on": True})[1]["selected"]
        self.assertNotIn("oldpack", selected)
        self.assertIn("alpha", selected)

    def test_cant_run_mod_needing_an_off_mod_does_not_block_play(self):
        self._cant_run(needs=["alpha"])
        config.write_json_atomic(self.state / "selection.json", ["oldpack"])   # an "on" from before
        with mock.patch("app.builder.state", return_value=dict(BUILD_STATE, code_cant_run=["oldpack"])):
            body = self.request("/api/state")[1]
        self.assertNotIn("Old Pack", body["play_block"] or "")

    def test_mod_needing_a_cant_run_mod_does_not_block_play(self):
        self._cant_run()
        gamma = self.settings.mods / "gamma"
        gamma.mkdir()
        (gamma / "mod.json").write_text(json.dumps({"name": "Gamma", "needs": ["oldpack"]}), encoding="utf-8")
        config.write_json_atomic(self.state / "selection.json", ["gamma"])
        with mock.patch("app.builder.state", return_value=dict(BUILD_STATE, code_cant_run=["oldpack"])):
            body = self.request("/api/state")[1]
        self.assertNotIn("Old Pack", body["play_block"] or "")

    def test_remove_off_leaves_a_cant_run_mod_alone(self):
        self._cant_run()
        config.write_json_atomic(self.state / "selection.json", ["alpha", "beta"])
        with mock.patch("app.transfer.to_recycle_bin") as bin_:
            code, body, _ = self.request("/api/mods/remove-off", {})
        self.assertEqual(code, 200, body)
        self.assertNotIn("oldpack", body["removed"])
        kept = {k["id"]: k["why"] for k in body["kept"]}
        self.assertIn("has no switch", kept["oldpack"])
        bin_.assert_not_called()


class QueueTests(unittest.TestCase):
    def test_a_page_load_is_never_refused_while_the_server_is_busy(self):
        httpd = server.make_server(mock.Mock(), 0)   # it accepts nothing yet: every connection waits in the queue
        self.addCleanup(httpd.server_close)
        for _ in range(40):
            self.addCleanup(socket.create_connection(httpd.server_address, timeout=5).close)


class StartupTests(unittest.TestCase):
    """python -m app: an unfinished mod download is put back before the page is served."""

    def _main(self, recover):
        events = []
        with tempfile.TemporaryDirectory() as tmp:
            settings = dataclasses.replace(config.Settings(), state=Path(tmp),
                                           game=make_game(Path(tmp) / "game"))
            httpd = mock.Mock()
            httpd.serve_forever.side_effect = lambda: events.append("serve")
            apps = []

            def make_server(app, port):
                apps.append(app)
                events.append("bound")
                return httpd

            def wait(app, edge, launched):
                for _ in range(100):  # serve_forever runs in a thread
                    if "serve" in events:
                        break
                    time.sleep(0.01)

            with mock.patch.object(app_main.config, "load", return_value=settings), \
                    mock.patch.object(app_main.server, "make_server", side_effect=make_server), \
                    mock.patch.object(app_main, "open_window", return_value=None), \
                    mock.patch.object(app_main, "wait_for_exit", side_effect=wait), \
                    mock.patch.object(app_main.releases, "recover",
                                      side_effect=lambda s, log=None: (events.append("recover"),
                                                                       recover())), \
                    mock.patch.object(app_main.server.App, "check_newer_in_background",
                                      lambda app: events.append("check newer")):
                app_main.main()
        return events, apps[0]

    def test_recover_runs_once_after_binding_and_before_serving(self):
        events, _ = self._main(lambda: None)
        self.assertEqual([e for e in events if e != "check newer"], ["bound", "recover", "serve"])

    def test_startup_starts_one_newer_release_check(self):
        events, _ = self._main(lambda: None)
        self.assertEqual(events.count("check newer"), 1)

    def test_a_failed_recover_shows_in_the_status_line(self):
        from app import releases

        def fail():
            raise releases.ReleaseError("Putting back the mods failed; close the folder.")

        events, app = self._main(fail)
        self.assertEqual([e for e in events if e != "check newer"], ["bound", "recover", "serve"])
        self.assertEqual((app.session.status, app.session.message),
                         ("error", "Putting back the mods failed; close the folder."))


class WindowTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        tmp = Path(self._tmp.name)
        self.settings = dataclasses.replace(config.Settings(), state=tmp / "state",
                                            game=make_game(tmp / "game"))
        self.settings_path = tmp / "settings.json"

    def _wait(self, seconds, handoff):
        app = server.App(self.settings, self.settings_path)
        launched = time.monotonic()
        edge = subprocess.Popen([sys.executable, "-c", f"import time; time.sleep({seconds})"])
        self.addCleanup(edge.kill)
        with mock.patch.object(app_main, "HANDOFF_SECONDS", handoff),                 mock.patch.object(app_main, "note"):
            thread = threading.Thread(target=app_main.wait_for_exit, args=(app, edge, launched),
                                      daemon=True)
            thread.start()
            thread.join(3)
            alive = thread.is_alive()
            app.quit.set()
            thread.join(5)
        self.assertFalse(thread.is_alive())
        return alive

    def test_quick_exit_is_a_handoff(self):
        self.assertTrue(self._wait(0, handoff=5.0))  # still serving until quit

    def test_late_exit_is_the_window_closing(self):
        self.assertFalse(self._wait(1, handoff=0.5))  # returned by itself

    def test_no_edge_serves_until_quit(self):
        app = server.App(self.settings, self.settings_path)
        thread = threading.Thread(target=app_main.wait_for_exit, args=(app, None, 0.0),
                                  daemon=True)
        thread.start()
        thread.join(1)
        self.assertTrue(thread.is_alive())
        app.quit.set()
        thread.join(5)
        self.assertFalse(thread.is_alive())



class LogRotationTests(unittest.TestCase):
    def test_big_manager_log_moves_to_dot_1_at_startup(self):
        with tempfile.TemporaryDirectory() as tmp:
            settings = dataclasses.replace(config.Settings(), state=Path(tmp))
            logs = Path(tmp) / "logs"
            logs.mkdir()
            log, old = logs / "manager.log", logs / "manager.log.1"
            log.write_text("small", encoding="utf-8")
            app_main.rotate_log(settings, limit=10)
            self.assertEqual(log.read_text(encoding="utf-8"), "small")
            self.assertFalse(old.exists())
            old.write_text("older", encoding="utf-8")
            log.write_text("x" * 11, encoding="utf-8")
            app_main.rotate_log(settings, limit=10)
            self.assertFalse(log.exists())
            self.assertEqual(old.read_text(encoding="utf-8"), "x" * 11)
            app_main.rotate_log(settings, limit=10)  # nothing to rotate: no error

    def test_limit_is_5_mb(self):
        self.assertEqual(app_main.LOG_LIMIT, 5 * 1024 * 1024)


class ExtrasApiTests(test_extras.ExtrasFixture):
    """SETTINGS > OFFLINE EXTRAS over HTTP, on test_extras' fake game and setup."""

    def setUp(self):
        super().setUp()
        self.settings_path = self.tmp / "manager" / "settings.json"
        self.app = server.App(self.settings, self.settings_path, web=self.tmp)
        self.httpd = server.make_server(self.app, 0)
        self.port = self.httpd.server_address[1]
        threading.Thread(target=self.httpd.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True).start()
        self.addCleanup(self.httpd.server_close)
        self.addCleanup(self.httpd.shutdown)
        for name in ("refresh_in_background", "finish_quit"):
            patch = mock.patch.object(self.app, name)
            patch.start()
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

    def test_the_saves_are_backed_up_first_or_the_player_is_asked(self):
        from app import savebackups
        (self.settings.game / "profile").mkdir(exist_ok=True)
        (self.settings.game / "profile" / "account.uid").write_text("x")
        with mock.patch.object(savebackups, "make", side_effect=savebackups.BackupError("the drive is full.")), \
                mock.patch("app.extras.change", return_value=[]) as change:
            self.assertEqual(self.ask("packs", False)[0], 202)
            self.wait()
            change.assert_not_called()
            shown, session = self.shown()
            self.assertEqual(shown["failed"], "Your saves could not be backed up: the drive is full. Nothing was changed; press "
                             "CHANGE to try again or to go on without a backup.")
            self.request("/api/extras", {"equipment": "packs", "diamond_dynasty": False, "without_backup": True})
            self.wait()
            change.assert_called_once()

    def ask(self, equipment, dd):
        return self.request("/api/extras", {"equipment": equipment, "diamond_dynasty": dd})

    def shown(self) -> tuple:
        body = self.request("/api/state")[1]
        return body["extras"], body["session"]

    def wait(self) -> None:
        deadline = time.monotonic() + 30
        while self.app.session.status in launcher.BUSY or self.app.changing:
            self.assertLess(time.monotonic(), deadline)
            time.sleep(0.005)

    def until(self, there) -> None:
        deadline = time.monotonic() + 30
        while not there():
            self.assertLess(time.monotonic(), deadline)
            time.sleep(0.005)

    def slow_download(self) -> None:
        """Diamond Dynasty's downloads get one picture, then wait for the file "go"."""
        self.put(self.setup_dir / "fake-dd.py", '''
content = dest / "packages" / "content"
content.mkdir(exist_ok=True)
(content / "one.webp").write_text("picture")
say("progress", text="Downloading the card pictures (about half an hour the first time)")
while not (ROOT / "go").exists():
    time.sleep(0.02)
''')
        self.addCleanup(lambda: self.put(self.setup_dir / "go", ""))

    def begin_download(self) -> None:
        self.slow_download()
        self.assertEqual(self.ask("owned", True)[0], 202)
        self.until(lambda: (self.app.session.snapshot()["progress"] or {}).get("title") == "Downloading the card pictures")

    IDLE = {"equipment": "game", "diamond_dynasty": False, "cannot": None, "unlocks_at_play": False, "unfinished": False,
            "failed": None, "running": False, "stopping": False}

    def test_a_change_from_begin_to_end(self):
        self.assertEqual(self.shown()[0], self.IDLE)
        self.slow_download()
        self.assertEqual(self.ask("owned", True),
                         (202, {"status": "downloading", "message": "Changing the offline extras ..."}))
        self.until(lambda: "one.webp" in str(list((self.game / "packages").rglob("*"))))
        self.until(lambda: (self.app.session.snapshot()["progress"] or {}).get("step") == 3)
        # the equipment is still what it was before the change began: half-way states are not shown
        found, session = self.shown()
        self.assertEqual(found, dict(self.IDLE, running=True))
        self.assertEqual(session["progress"]["title"], "Downloading the card pictures")
        self.put(self.setup_dir / "go", "")
        self.wait()
        found, session = self.shown()
        self.assertEqual(found, dict(self.IDLE, equipment="owned", diamond_dynasty=True))
        self.assertEqual((session["status"], session["message"], session["progress"]),
                         ("idle", "All the equipment is unlocked, and Diamond Dynasty offline is on.", None))
        self.assertTrue(self.app.settings.keep_equipment_unlocked)
        self.assertTrue(config.load(self.settings_path).keep_equipment_unlocked)

    def test_a_change_without_diamond_dynasty(self):
        self.assertEqual(self.ask("packs", False)[1]["status"], "applying")
        self.wait()
        self.assertEqual(self.app.session.message, "The equipment is earned from packs, and Diamond Dynasty offline is off.")
        self.ask("game", False)
        self.wait()
        self.assertEqual(self.app.session.message, "The equipment is as the game has it, and Diamond Dynasty offline is off.")

    def test_the_setups_warnings_are_shown(self):
        self.put(self.setup_dir / "fake-dd.py", 'say("warning", text="Some card pictures failed.")')
        self.ask("packs", True)
        self.wait()
        self.assertEqual((self.app.session.status, self.app.session.message),
                         ("idle", "The equipment is earned from packs, and Diamond Dynasty offline is on. Not everything "
                                  "went well: Some card pictures failed."))

    def test_bad_values(self):
        for body in ({}, [], {"equipment": "owned"}, {"diamond_dynasty": True},
                     {"equipment": "all", "diamond_dynasty": False}, {"equipment": None, "diamond_dynasty": False},
                     {"equipment": ["owned"], "diamond_dynasty": False}, {"equipment": "owned", "diamond_dynasty": 1}):
            with self.subTest(body):
                code, answer = self.request("/api/extras", body)
                self.assertEqual(code, 400)
                self.assertIn("equipment", answer["error"])
        self.assertEqual(self.runs(), [])

    def test_refused_with_nothing_begun(self):
        before = self.snapshot()

        def refused(*choice) -> str:
            code, answer = self.ask(*choice)
            self.assertEqual(code, 409, answer)
            return answer["error"]
        self.assertIn("Diamond Dynasty offline needs the added equipment", refused("game", True))
        self.assertEqual(refused("game", False), "That is how the game is set already, so there is nothing to change.")
        self.games = [{"pid": 8, "exe": str(self.game / "mlb.exe")}]
        self.assertEqual(refused("owned", False), "MLB The Show 26 is running; close the game, then try again.")
        self.games = []
        self.programs = [{"pid": 9, "name": "pythonw.exe", "exe": str(self.setup_dir / "python" / "pythonw.exe")}]
        self.assertEqual(refused("owned", False), "Fastball is open; close Fastball's window, then try again.")
        self.programs = []
        self.app.settings.setup = None
        why = "Choose the Fastball setup folder in SETTINGS (Setup folder) first; it makes these changes."
        self.assertEqual(refused("owned", False), why)
        self.assertEqual(self.shown()[0], dict(self.IDLE, cannot=why))
        self.app.settings.setup = self.setup_dir
        for status, doing in (("building", "the game is being built"), ("running", "the game is running"),
                              ("downloading", "mods are being downloaded")):
            with self.subTest(status):
                self.app.session.set(status, "x")
                self.assertEqual(refused("owned", False), f"Cannot change the offline extras while {doing}; wait for that "
                                                          "to finish, then try again.")
        self.app.session.set("idle", "")
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(self.runs(), [])

    def test_a_half_taken_out_equipment_can_be_finished(self):
        self.originals()
        self.items(3, 0)   # listed and locked, without packages: a stop between two steps of the setup
        self.assertEqual(self.shown()[0], dict(self.IDLE, unfinished=True))
        self.assertEqual(self.ask("game", False)[0], 202)
        self.wait()
        self.assertEqual(self.shown()[0], self.IDLE)
        self.assertEqual(self.ask("game", False)[0], 409)

    def old_mod(self) -> Path:
        """The All Equipment mod, downloaded and on, whose folder the start could not put away."""
        folder = self.app.settings.mods / "all-equipment"
        self.put(folder / "mod.json", '{"name": "All Equipment"}')
        self.put(self.app.settings.state / "installed.json", '{"all-equipment": "2026.12.11"}')
        self.put(self.app.settings.state / "selection.json", '["all-equipment"]')
        return folder

    def test_the_old_mod_is_put_away_before_a_change(self):
        folder = self.old_mod()
        self.assertEqual(self.ask("packs", False)[0], 202)
        self.wait()
        self.assertFalse(folder.exists())
        self.assertEqual(self.shown()[0], dict(self.IDLE, equipment="packs"))   # the player's choice, not the mod's
        self.assertFalse(config.load(self.settings_path).keep_equipment_unlocked)

    def test_the_old_mod_is_put_away_before_play(self):
        folder, seen = self.old_mod(), []
        with mock.patch.object(launcher, "start", side_effect=lambda selected, settings, *args, **kwargs: seen.append(
                (folder.exists(), selected, settings.keep_equipment_unlocked))):
            self.app.play()
        self.assertEqual(seen, [(False, set(), True)])
        self.assertTrue(config.load(self.settings_path).keep_equipment_unlocked)

    def test_a_take_over_that_goes_wrong_stops_neither(self):
        with mock.patch.object(extras, "take_over", side_effect=RuntimeError("odd")):
            self.assertEqual(self.ask("packs", False)[0], 202)
            self.wait()
        self.assertEqual(self.shown()[0], dict(self.IDLE, equipment="packs"))

    def test_items_that_wait_for_the_next_play(self):
        """The All Equipment mod was on and never played. The page says that PLAY unlocks the items, and the state that
        the files show is a real choice then: it keeps them from being unlocked."""
        self.app.settings.keep_equipment_unlocked = True
        self.assertEqual(self.shown()[0], dict(self.IDLE, unlocks_at_play=True))
        self.assertEqual(self.ask("game", False)[0], 202)
        self.wait()
        self.assertEqual(self.shown()[0], self.IDLE)
        self.assertEqual(self.app.session.message, "The equipment is as the game has it, and Diamond Dynasty offline is off.")
        self.assertFalse(config.load(self.settings_path).keep_equipment_unlocked)
        self.assertEqual(self.runs(), [])
        self.assertEqual(self.ask("game", False)[0], 409)
        self.app.settings.keep_equipment_unlocked = True
        self.assertEqual(self.ask("owned", False)[0], 202)   # at once instead of at PLAY
        self.wait()
        self.assertEqual(self.shown()[0], dict(self.IDLE, equipment="owned"))

    def test_everything_else_waits_and_stop_keeps_the_downloads(self):
        self.begin_download()
        for path, sent in (("/api/play", {}), ("/api/build", {}), ("/api/get-mods", {"ids": []}),
                           ("/api/settings", {"port": 8700}), ("/api/remove-mod", {"id": "alpha"}), ("/api/quit", {}),
                           ("/api/update/all", {}), ("/api/update/download", {}), ("/api/update/apply", {}),
                           ("/api/restore", {}), ("/api/backup-profile", {}),
                           ("/api/extras", {"equipment": "packs", "diamond_dynasty": False})):
            with self.subTest(path), mock.patch.object(server.selfupdate, "can_update", return_value=None):
                self.app._newer = {"release": "2026.12.99"} if path == "/api/update/download" else None
                code, answer = self.request(path, sent)
                self.assertEqual(code, 409, answer)
                self.assertIn("the offline extras are being changed", answer["error"].lower())
        self.app._newer = None
        self.assertFalse(self.app.quit.is_set())
        self.assertFalse(self.settings_path.exists())
        with mock.patch.object(fastball, "stop") as stop:   # the page sees "stopping" before the setup has ended
            self.assertEqual(self.request("/api/extras/stop", {}), (200, {"status": "stopping"}))
            stop.assert_called_once_with()
            self.assertEqual(self.shown()[0], dict(self.IDLE, running=True, stopping=True))
        self.assertEqual(self.request("/api/extras/stop", {}), (200, {"status": "stopping"}))
        self.wait()
        found, session = self.shown()
        self.assertEqual(found, dict(self.IDLE, equipment="packs"))   # what the setup had finished
        self.assertEqual((session["status"], session["progress"]), ("idle", None))
        self.assertIn("stopped", session["message"])
        self.assertIn("kept", session["message"])
        self.assertTrue((self.game / "packages" / "content" / "one.webp").exists())
        self.assertFalse(self.app.settings.keep_equipment_unlocked)
        self.assertEqual(self.request("/api/extras/stop", {}), (200, {"status": "stopped"}))   # nothing runs
        self.assertFalse(fastball._cancelled and self.app.changing)
        self.put(self.setup_dir / "go", "")
        self.assertEqual(self.ask("owned", True)[0], 202)   # the next try goes on
        self.wait()
        self.assertEqual(self.shown()[0], dict(self.IDLE, equipment="owned", diamond_dynasty=True))

    def test_stop_before_the_jobs_thread_has_begun(self):
        real = extras.change

        def change(*args, **kwargs):
            self.assertEqual(self.app.stop_extras(), (200, {"status": "stopping"}))
            return real(*args, **kwargs)
        with mock.patch.object(extras, "change", change):
            self.ask("owned", False)
            self.wait()
        self.assertEqual(self.app.session.status, "idle")
        self.assertIn("stopped", self.app.session.message)
        self.assertEqual(self.runs(), [])

    def test_a_failure_is_shown_as_it_is(self):
        self.put(self.setup_dir / "fake-dd.py", 'say("error", text="The card list could not be downloaded.");'
                                                'say("end", result="failed"); sys.exit(1)')
        self.ask("owned", True)
        self.wait()
        found, session = self.shown()
        said = "The card list could not be downloaded. For now the equipment is earned from packs."
        self.assertEqual(found, dict(self.IDLE, equipment="packs", failed=said))
        self.assertEqual((session["status"], session["message"]), ("error", said))
        self.app.session.set("error", "Another job's error.")   # the page shows only its own
        self.assertIsNone(self.shown()[0]["failed"])
        self.app.session.set("idle", said)
        self.assertIsNone(self.shown()[0]["failed"])

    def test_the_games_files_are_not_read_while_a_job_changes_them(self):
        self.shown()
        with mock.patch.object(extras, "state", side_effect=AssertionError("read")):
            for status in ("applying", "building", "downloading"):
                self.app.session.set(status, "x")
                self.assertEqual(self.shown()[0], self.IDLE)
        self.app.session.set("running", "x")   # the game's menu (F1) may change it now
        self.items(3, 3)
        self.assertEqual(self.shown()[0]["equipment"], "owned")

    def test_the_state_is_there_when_the_mods_cannot_be_read(self):
        self.put(self.settings.mods / "bad" / "mod.json", "{")
        self.assertEqual(self.shown()[0], self.IDLE)

    def test_stop_leaves_another_job_alone(self):
        with mock.patch.object(fastball, "stop") as stop:
            self.app.session.set("building", "x")
            self.assertEqual(self.request("/api/extras/stop", {}), (200, {"status": "stopped"}))
        stop.assert_not_called()


if __name__ == "__main__":
    unittest.main()
