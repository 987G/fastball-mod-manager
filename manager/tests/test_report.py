"""app/report.py and app/supportapi.py: what a problem report holds, what never gets into it, and the requests of the
REPORT A PROBLEM and SAVE BACKUPS parts of the page. The \\x65 and \\x40 keep user paths and addresses out of this
file, which check_release.py would not let be published."""
import dataclasses
import http.client
import io
import json
import os
import threading
import time
import unittest
import zipfile
from pathlib import Path
from unittest import mock
from urllib.parse import parse_qs, urlsplit

from app import builder, config, launcher, redact, report, savebackups, server
from tests.fixtures import PackFixture

WHO = "Marvolo Quillfeather"


class Case(PackFixture):
    def setUp(self):
        super().setUp()
        self.logs = self.settings.state / "logs"
        self.setup = self.game.parent / "Fastball"
        self.settings = dataclasses.replace(self.settings, setup=self.setup, build_out=self.game.parent / "build")
        self.write(self.logs / "manager.log", "[manager] old\n[error] The build failed.\n[idle]\n")
        self.write(self.logs / "build.log", "build line\n")
        self.write(self.game / "logs" / "mlb.log", f"[host] log: C:\\Us\x65rs\\{WHO}\\x\nFATAL: access violation\n")
        self.write(self.game / "logs" / "packages-server.log", "server line\n")
        self.write(self.setup / "logs" / "setup-20260101-000000.log", "the old one\n")
        self.write(self.setup / "logs" / "setup-20260102-000000.log", "the new one\n")
        os.utime(self.setup / "logs" / "setup-20260101-000000.log", (1, 1))
        self.write(self.setup / "VERSION", "0.2.2+abc\n")
        self.write(self.game / "mlb.cfg", "MLB_FULLSCREEN=1\nMLB_NICKNAME=Philippa\n")
        self.write(self.game / "profile" / "account.uid", "SAVEDATA")
        for patch in (mock.patch.object(config, "drive_candidates", return_value=[]),
                      mock.patch.object(redact, "for_this_pc", lambda names, profiles, ids, folders: redact.Cleaner(
                          user=WHO, homes=["C:\\Us\x65rs\\" + WHO], pcs=["ATTIC-TOWER9"], names=names, profiles=profiles,
                          mod_ids=ids, folders=folders))):
            patch.start()
            self.addCleanup(patch.stop)
        self.app = server.App(self.settings, self.settings.state / "settings.json")

    @staticmethod
    def write(path, text):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(text if isinstance(text, bytes) else text.encode("utf-8"))

    def files(self) -> dict:
        items = report.gather(self.app)
        with zipfile.ZipFile(io.BytesIO(report.pack(items))) as z:
            self.assertIsNone(z.testzip())
            return {n: z.read(n).decode("utf-8") for n in z.namelist()}


class GatherTests(Case):
    def test_what_is_inside(self):
        got = self.files()
        self.assertEqual(list(got), ["summary.txt", "manager.log", "build.log", "mlb.log", "packages-server.log", "setup.log",
                                     "mlb.cfg"])
        self.assertEqual(got["setup.log"], "the new one\n")
        self.assertIn("FATAL", got["mlb.log"])

    def test_while_a_job_runs_it_does_not_read_the_files_that_job_replaces(self):
        self.app.state(False)
        self.app.session.set("downloading", "Changing the offline extras ...")
        with mock.patch.object(server.extras, "state", side_effect=AssertionError("read the game's files")):
            self.assertRegex(self.files()["summary.txt"], r"Offline extras: equipment ")

    def test_the_summary(self):
        self.pack("Real Rosters", {"CROSS/OTHER.BIN": b"x"}, {"name": "Real Rosters", "version": "2.1"})
        self.app.settings = dataclasses.replace(self.settings, text_size="large")
        said = self.files()["summary.txt"]
        for part in ("Manager: a developer copy", "Fastball's setup: 0.2.2+abc", "Windows: Windows ", "GB free",
                     "Last error: The build failed. (an earlier one)", "1 on, 0 off", "Real Rosters 2.1", "text_size: large",
                     "Offline extras: ", "Updates: ", "Build with the mods: ", "crash.txt: there is none"):
            self.assertIn(part, said)
        self.assertNotIn("cannot be told", said)

    def test_names_are_gone_from_every_file(self):
        line = (f"C:\\Us\x65rs\\{WHO}\\x C:\\\\Us\x65rs\\\\{WHO.upper()}\\\\x c:/us\x65rs/marvol~1/x marvolo attic-tower9 "
                "me\x40mail.example Philippa MARVO1~1\n")
        for path in (self.logs / "manager.log", self.logs / "build.log", self.logs / "game-stdout.log", self.game / "logs" / "mlb.log",
                     self.game / "logs" / "crash-1.txt", self.game / "logs" / "packages-server.log",
                     self.setup / "logs" / "setup-20260102-000000.log"):
            self.write(path, line.encode("utf-16") if "crash" in path.name else line)
        self.write(self.game / "mlb.cfg", "MLB_NICKNAME=Philippa\n# " + line)
        self.app.session.set("error", "Cannot read " + line)
        self.app.settings = dataclasses.replace(self.settings, profile_override=self.game.parent / "Philippa's saves")
        got = self.files()
        self.assertEqual(len(got), 9)
        for name, text in got.items():
            for who in ("marvol", "quillfeather", "attic-tower9", "mail.example", "philippa"):
                self.assertNotIn(who, text.lower(), name)

    def test_what_was_typed_is_in_no_file(self):
        ask = '[host] swkbd: ShowKeyboard from main+0x1 (UTF-16 out): "First Name" (1-12 units, disabled keys 0x26) -> "'
        self.write(self.game / "logs" / "mlb.log", ask + 'Tamsin"\n' + "[host] a long log\n" * 200000 + "batting: TAMSIN\n")
        self.write(self.logs / "game-stdout.log", ask + 'Birkwhistle"\n[host] hid: controller 1 "Tamsin\'s pad" connected as player 1\n')
        self.write(self.logs / "manager.log", "[manager] tamsin birkwhistle\n")
        got = self.files()
        self.assertIn("-> [typed]", got["game-output.log"])
        self.assertIn("batting: [user]", got["mlb.log"])
        for name, text in got.items():
            self.assertNotRegex(text.lower(), "tamsin|birkwhistle", name)

    def test_folders_are_called_what_they_are(self):
        self.write(self.logs / "manager.log", f"Launching {self.game}\\mlb.exe with {self.settings.state}\\x and D:\\Tamsin B\\x.log\n")
        got = self.files()
        self.assertEqual(got["manager.log"], "Launching [game]\\mlb.exe with [state]\\x and D:\\[...]\\x.log\n")
        self.assertIn("  game: [game]\n", got["summary.txt"])
        self.assertIn("PLAY starts: [game]\\mlb.exe", got["summary.txt"])

    def test_nothing_private_is_ever_read(self):
        """Every file of the folders around it says SECRET; only the logs' names may come along."""
        secret = ("profile/save/0/CARR/SAVE_000", "profile/offline-packages/key.pem", "profile/offline-packages/cert.pem",
                  "profile/offline-packages/dd-trace/1.json", "profile/offline-packages/state.json", "logs/key.pem",
                  "logs/dd-trace/1.json", "logs/mlb.dmp", "save-backups/profile-auto-20260101-000000/account.uid")
        for rel in secret:
            self.write(self.game / rel, "SECRET")
        for rel in ("chrome/Default/Cookies", "edge/Login Data", "music/picks.json", "logs/manager.log.old"):
            self.write(self.settings.state / rel, "SECRET")
        for name, text in self.files().items():
            self.assertNotIn("SECRET", text, name)
            self.assertNotIn("SAVEDATA", text, name)

    def test_crash_reports_the_newest_three(self):
        for n in range(5):
            self.write(self.game / "logs" / f"crash-{n}.txt", f"crash {n}")
            os.utime(self.game / "logs" / f"crash-{n}.txt", (1000 + n, 1000 + n))
        got = self.files()
        self.assertEqual([got.get(f"crash-{n}.txt") for n in (1, 2, 3, 4)], ["crash 4", "crash 3", "crash 2", None])

    def test_the_logs_are_those_of_the_exe_play_starts(self):
        self.write(self.settings.build_out / "logs" / "mlb.log", "from the build\n")
        with mock.patch.object(self.app, "_exe_folder", return_value=self.settings.build_out):
            self.assertEqual(self.files()["mlb.log"], "from the build\n")

    def test_sizes(self):
        import random
        noise = random.Random(1)
        big = "".join(f"{noise.getrandbits(400):x} C:\\Us\x65rs\\{WHO}\\{n}\n" for n in range(45000))
        for path in (self.logs / "manager.log", self.logs / "build.log", self.logs / "game-stdout.log", self.game / "logs" / "mlb.log",
                     self.game / "logs" / "packages-server.log", self.setup / "logs" / "setup-20260102-000000.log",
                     *(self.game / "logs" / f"crash{n}.log" for n in range(4)), self.game / "mlb.cfg"):
            self.write(path, "first line\n" + big + "last line\n")
        items = report.gather(self.app)
        self.assertLess(sum(len(i.data) for i in items), report.MAX_ZIP)
        self.assertLess(len(report.pack(items)), report.MAX_ZIP)
        for item in items[1:]:
            self.assertTrue(item.data.endswith(b"last line\n"), item.name)
            self.assertNotIn(b"arvolo", item.data)
        log = next(i for i in items if i.name == "mlb.log").data
        self.assertTrue(log.startswith(b"first line\n"))   # the game says its version and settings first

    def test_the_cut_never_shows_half_a_name(self):
        cap = report.KINDS["build.log"][1]
        for extra in range(0, 60, 7):
            self.write(self.logs / "build.log", (f"C:\\Us\x65rs\\{WHO}\\" * 20 + "\n") * 2000 + "x" * extra)
            text = self.files()["build.log"]
            self.assertLessEqual(len(text), cap + 10)
            self.assertNotIn("volo", text)
            self.assertNotIn("feather", text)

    def test_one_endless_line(self):
        self.write(self.logs / "build.log", f"C:\\Us\x65rs\\{WHO}\\" * 60000)
        self.assertNotIn("feather", self.files()["build.log"])

    def test_utf16_with_a_cut(self):
        self.write(self.logs / "build.log", ("line of a wide log\n" * 40000).encode("utf-16"))
        self.assertIn("line of a wide log\nline of", self.files()["build.log"])

    def test_missing_and_held_files_never_stop_it(self):
        real = open

        def held(path, *args, **kwargs):
            if str(path).endswith(("mlb.log", "manager.log")):
                raise PermissionError(13, "The process cannot access the file", str(path))
            return real(path, *args, **kwargs)
        (self.logs / "build.log").unlink()
        with mock.patch("builtins.open", held):
            got = self.files()
        self.assertNotIn("mlb.log", got)
        self.assertIn("mlb.log: could not be read (PermissionError", got["summary.txt"])
        self.assertIn("build.log: there is none", got["summary.txt"])

    def test_everything_broken_still_gives_a_summary(self):
        broken = RuntimeError("all is lost")
        with mock.patch.object(self.app, "state", side_effect=broken), mock.patch.object(self.app, "_exe_folder", side_effect=broken), \
                mock.patch("app.mods.load_all", side_effect=OSError("no")), mock.patch("app.report._registry", side_effect=broken), \
                mock.patch("app.releases.release_info", side_effect=broken):
            got = self.files()
        self.assertIn("all is lost", got["summary.txt"])
        self.assertIn("manager.log", got)

    def test_the_page_on_github(self):
        address = report.page("own/repo", "2026.12.16", "0.2.2+4bb5a02")
        self.assertLess(len(address), 500)
        body = parse_qs(urlsplit(address).query)["body"][0]
        self.assertIn("What happened?", body)
        self.assertIn("What did you expect?", body)
        self.assertIn("Manager 2026.12.16, Fastball 0.2.2\n", body)
        odd = report.page("own/repo", "a developer copy", "C:\\Us\x65rs\\x y&title=z")
        self.assertIn("Manager unknown, Fastball unknown", parse_qs(urlsplit(odd).query)["body"][0])


class ApiTests(Case):
    def setUp(self):
        super().setUp()
        self.httpd = server.make_server(self.app, 0)
        self.port = self.httpd.server_address[1]
        threading.Thread(target=self.httpd.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True).start()
        self.addCleanup(self.httpd.server_close)
        self.addCleanup(self.httpd.shutdown)
        patch = mock.patch.object(self.app, "refresh_in_background")
        patch.start()
        self.addCleanup(patch.stop)

    def request(self, path, body=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=20)
        try:
            conn.request("GET" if body is None else "POST", path, None if body is None else json.dumps(body),
                         {} if body is None else {"Content-Type": "application/json"})
            resp = conn.getresponse()
            return resp.status, json.loads(resp.read())
        finally:
            conn.close()

    def wait(self):
        until = time.monotonic() + 20
        while self.app.session.status in launcher.BUSY:
            self.assertLess(time.monotonic(), until)
            time.sleep(0.005)

    def test_report_made_looked_at_and_saved(self):
        code, made = self.request("/api/report/make", {})
        self.assertEqual(code, 200)
        self.assertEqual(made["files"][0]["name"], "summary.txt")
        self.assertFalse((self.settings.state / "reports").exists())   # nothing is saved yet
        code, seen = self.request(f"/api/report/file?id={made['id']}&name=mlb.log")
        self.assertEqual((code, seen["text"]), (200, "[host] log: C:\\Us\x65rs\\[user]\\x\nFATAL: access violation\n"))
        self.write(self.game / "logs" / "mlb.log", "something newer\n")
        with mock.patch("app.actions.show_file") as show:
            code, saved = self.request("/api/report/save", {"id": made["id"]})
        self.assertEqual(code, 200)
        show.assert_called_once_with(Path(saved["path"]))
        with zipfile.ZipFile(saved["path"]) as z:
            self.assertEqual(z.read("mlb.log").decode(), seen["text"])   # what was looked at is what is saved
            self.assertEqual(z.namelist(), [f["name"] for f in made["files"]])
        for path, body in (("/api/report/save", {"id": "x"}), ("/api/report/save", []), ("/api/report/file?id=x&name=mlb.log", None),
                           (f"/api/report/file?id={made['id']}&name=../x", None), ("/api/report/none", {}), ("/api/report/make", None)):
            self.assertEqual(self.request(path, body)[0], 404, path)

    def test_github(self):
        with mock.patch("os.startfile", create=True) as start:
            code, _ = self.request("/api/report/page", {})
        self.assertEqual(code, 200)
        self.assertTrue(start.call_args.args[0].startswith(f"https://github.com/{config.PROJECT_REPO}/issues/new?body="))

    def test_backups_listed_and_put_back(self):
        savebackups.make(self.settings, self.game / "profile", "before a test", lambda _line: None)
        self.write(self.game / "profile" / "account.uid", "changed")
        state = self.request("/api/state")[1]["saves"]
        self.assertEqual((state["auto"], state["last"]["why"]), (True, "before a test"))
        code, listed = self.request("/api/saves")
        self.assertEqual((code, listed["profile"], len(listed["backups"])), (200, str(self.game / "profile"), 1))
        wanted = {"id": listed["backups"][0]["id"]}
        with mock.patch("app.procs.running_games", return_value=[{"pid": 1, "exe": "x"}]):
            code, body = self.request("/api/saves/restore", wanted)
        self.assertEqual((code, body["error"]), (409, "Close the game first, then put the backup back."))
        self.app.session.set("building", "")
        self.assertEqual(self.request("/api/saves/restore", wanted)[0], 409)
        self.app.session.set("idle", "")
        for bad in ({}, [], {"id": "auto:../x"}):
            self.assertEqual(self.request("/api/saves/restore", bad)[0], 404)
        self.assertEqual(self.request("/api/saves/restore", wanted)[0], 202)
        self.wait()
        self.assertEqual(self.app.session.status, "idle", self.app.session.message)
        self.assertEqual((self.game / "profile" / "account.uid").read_text(), "SAVEDATA")

    def test_the_folder_opens(self):
        with mock.patch("os.startfile", create=True) as start:
            self.assertEqual(self.request("/api/open", {"what": "save-backups"})[0], 200)
        start.assert_called_once_with(str(self.game / savebackups.FOLDER))

    def test_the_switch(self):
        self.assertEqual(self.request("/api/settings", {"auto_save_backups": False})[0], 200)
        self.assertFalse(self.request("/api/state")[1]["saves"]["auto"])

    def test_a_job_whose_backup_fails_asks(self):
        with mock.patch.object(savebackups, "make", side_effect=savebackups.BackupError("the drive is full.")):
            for job, step in (("update", "fastball"), ("extras", "")):
                with self.assertRaises(savebackups.BackupError) as caught:
                    self.app.support.keep(job, without=False)(step)
                self.assertIn("could not be backed up: the drive is full.", str(caught.exception))
                self.assertEqual(self.request("/api/state")[1]["saves"]["failed"][job], "the drive is full.")
                self.app.support.keep(job, without=True)(step)
                self.assertIsNone(self.request("/api/state")[1]["saves"]["failed"][job])

    def test_play_makes_one_before_the_files_change(self):
        order = []
        real = savebackups.make
        with mock.patch.object(savebackups, "make", side_effect=lambda *a, **k: (order.append("backup"), real(*a, **k))[1]), \
                mock.patch("app.applier.apply", side_effect=lambda *a, **k: order.append("files")), \
                mock.patch.object(launcher, "_run_game", side_effect=lambda *a: order.append("game") or 0), \
                mock.patch.object(builder, "state", return_value={"up_to_date": True}):
            for _ in range(2):
                self.request("/api/play", {})
                self.wait()
                self.assertEqual(self.app.session.status, "idle", self.app.session.message)
        self.assertEqual(order, ["backup", "files", "game", "files", "game"])
        said = [line for line in self.app.session.log if line.startswith("[applying]")]
        self.assertEqual(said.count("[applying] Backing up your saves ..."), 1)
        self.assertEqual(said[said.index("[applying] Backing up your saves ...") + 1],
                         "[applying] Installing and removing file mods ...")


if __name__ == "__main__":
    unittest.main()
