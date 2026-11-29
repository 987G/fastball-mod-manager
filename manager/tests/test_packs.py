"""Game-file packs: a mod folder holding replacement game files under romfs\\ (rosters, textures)."""
import dataclasses
import json
import os
import stat
import tempfile
import threading
import unittest
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from unittest import mock

from app import applier, config, launcher, mods, packs, server

ODD = "Clubhouse Real Rosters + 2026 Draft (Nov 23 2026)"
PLAYERS, TEAMS, OTHER = "FRONTEND/STATS/PLAYERS.BIN", "FRONTEND/STATS/TEAMS.BIN", "CROSS/OTHER.BIN"
GAME_FILES = {PLAYERS: b"original players", TEAMS: b"original teams!", OTHER: b"left alone"}
ROSTER = {PLAYERS: b"real rosters, a longer file", TEAMS: b"real teams"}
MANIFEST = {"name": ODD, "author": "Clubhouse", "version": "2.1", "description": "Real rosters."}


class PackFixture(unittest.TestCase):
    """A fake game folder (romfs + romfs_list.tsv) and a mods folder, both in a temp folder."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        root = Path(self._tmp.name) / "with space"
        self.game = root / "MLB The Show 26"
        self.romfs = self.game / "game" / "romfs"
        (self.game / "mlb.exe").parent.mkdir(parents=True, exist_ok=True)
        (self.game / "mlb.exe").write_bytes(b"MZ")  # a game folder: mlb.exe beside game/romfs
        offset = 0
        lines = ["106\t0\t/CHANGELIST.TXT"]
        for rel, data in GAME_FILES.items():
            (self.romfs / rel).parent.mkdir(parents=True, exist_ok=True)
            (self.romfs / rel).write_bytes(data)
            lines.append(f"{len(data)}\t{offset}\t/{rel}")
            offset += len(data)
        self.tsv = self.game / "game" / "romfs_list.tsv"
        self.tsv.write_bytes(("\r\n".join(lines) + "\r\n").encode("utf-8"))
        self.settings = dataclasses.replace(config.Settings(), game=self.game, mods=root / "mods",
                                            state=root / "state")
        self.settings.mods.mkdir(parents=True)
        no_game = mock.patch("app.procs.running_games", return_value=[])
        no_game.start()
        self.addCleanup(no_game.stop)
        packs.forget_hashes()

    def pack(self, folder: str, files: dict, manifest: dict | None = None, sub: str = "romfs") -> Path:
        path = self.settings.mods / folder
        path.mkdir(parents=True)
        (path / "mod.json").write_text(json.dumps(manifest if manifest is not None else
                                                  dict(MANIFEST, name=folder)), encoding="utf-8")
        for rel, data in files.items():
            (path / sub / rel).parent.mkdir(parents=True, exist_ok=True)
            (path / sub / rel).write_bytes(data)
        return path

    def all_mods(self) -> list:
        return mods.load_all(self.settings)

    def mod(self, mod_id: str):
        return next(m for m in self.all_mods() if m.id == mod_id)

    def snapshot(self) -> dict:
        return {p.relative_to(self.game / "game").as_posix(): p.read_bytes()
                for p in (self.game / "game").rglob("*") if p.is_file()}

    def tsv_sizes(self) -> dict:
        out = {}
        for line in self.tsv.read_text(encoding="utf-8").splitlines():
            size, _offset, path = line.split("\t")
            out[path] = int(size)
        return out

    def apply(self, steps):
        applier.apply(steps, self.all_mods(), self.settings, lambda line: None)

    def journal(self) -> list:
        return json.loads((self.settings.state / "journal.json").read_text(encoding="utf-8"))

    def backups(self, mod_id: str = ODD) -> Path:
        return self.game / "mod-backups" / mod_id


class RecognitionTests(PackFixture):
    def test_romfs_folder_and_no_files_steps_is_a_pack(self):
        folder = self.pack(ODD, ROSTER, MANIFEST)
        mod = self.mod(ODD)
        self.assertEqual(mod.id, ODD)
        self.assertEqual(mod.name, ODD)
        self.assertEqual(mod.version, "2.1")
        self.assertEqual(mod.romfs, folder / "romfs")
        self.assertIsNone(mod.files)
        self.assertTrue(mod.has_files)

    def test_romfs_key_names_the_subfolder(self):
        folder = self.pack("p", ROSTER, {"name": "P", "romfs": "data"}, sub="data")
        self.assertEqual(self.mod("p").romfs, folder / "data")

    def test_files_steps_beside_a_romfs_folder_is_not_a_pack(self):
        files = {"cwd": "{mod}", "install": ["x"], "uninstall": ["x"], "status": ["x"],
                 "installed_when": "x"}
        self.pack("scripted", ROSTER, {"name": "S", "files": files})
        mod = self.mod("scripted")
        self.assertIsNone(mod.romfs)
        self.assertTrue(mod.has_files)

    def test_a_mod_without_files_or_romfs_changes_no_game_files(self):
        self.pack("plain", {}, {"name": "Plain", "runtime": {"branch": "b"}})
        mod = self.mod("plain")
        self.assertIsNone(mod.romfs)
        self.assertFalse(mod.has_files)

    def test_romfs_key_with_files_steps_is_refused(self):
        self.pack("both", ROSTER, {"name": "B", "romfs": "romfs", "files": {"cwd": "{mod}"}})
        with self.assertRaisesRegex(mods.ManifestError, "both"):
            self.all_mods()

    def test_romfs_key_must_name_a_folder_inside_the_mod(self):
        for bad in ("missing", "../elsewhere", "", 5):
            with self.subTest(bad=bad):
                folder = self.pack("bad", {}, {"name": "B", "romfs": bad})
                (folder.parent / "elsewhere").mkdir(exist_ok=True)
                with self.assertRaises(mods.ManifestError):
                    self.all_mods()
                for p in sorted(folder.rglob("*"), reverse=True):
                    p.unlink() if p.is_file() else p.rmdir()
                folder.rmdir()


class RoundTripTests(PackFixture):
    def test_on_then_off_restores_every_byte(self):
        self.pack(ODD, ROSTER, MANIFEST)
        before = self.snapshot()
        mod = self.mod(ODD)
        self.assertFalse(applier.is_installed(mod, self.settings))
        self.assertEqual(applier.plan({ODD}, self.all_mods(), self.settings), [("install", ODD)])

        self.apply([("install", ODD)])
        for rel, data in ROSTER.items():
            self.assertEqual((self.romfs / rel).read_bytes(), data)
            self.assertEqual((self.backups() / "romfs" / rel).read_bytes(), GAME_FILES[rel])
        self.assertEqual((self.romfs / OTHER).read_bytes(), GAME_FILES[OTHER])
        record = json.loads((self.backups() / "record.json").read_text(encoding="utf-8"))
        self.assertEqual(sorted(e["path"] for e in record["files"]), sorted(ROSTER))
        entry = next(e for e in record["files"] if e["path"] == PLAYERS)
        self.assertEqual(entry["original"], packs.sha256_bytes(GAME_FILES[PLAYERS]))
        self.assertEqual(entry["pack"], packs.sha256_bytes(ROSTER[PLAYERS]))
        sizes = self.tsv_sizes()
        self.assertEqual(sizes["/" + PLAYERS], len(ROSTER[PLAYERS]))
        self.assertEqual(sizes["/" + TEAMS], len(ROSTER[TEAMS]))
        self.assertEqual(sizes["/" + OTHER], len(GAME_FILES[OTHER]))
        self.assertEqual((self.tsv.parent / "romfs_list.tsv.orig").read_bytes(), before["romfs_list.tsv"])
        self.assertTrue(self.tsv.read_bytes().endswith(b"\r\n"))
        self.assertTrue(applier.is_installed(mod, self.settings))
        self.assertEqual(applier.plan({ODD}, self.all_mods(), self.settings), [])
        self.assertEqual(applier.plan(set(), self.all_mods(), self.settings), [("uninstall", ODD)])
        self.assertEqual(self.journal()[-1], {"step": ["install", ODD], "status": "done",
                                              "output": self.journal()[-1]["output"]})

        self.apply([("uninstall", ODD)])
        after = self.snapshot()
        after.pop("romfs_list.tsv.orig")
        self.assertEqual(after, before)
        self.assertFalse(self.backups().exists())
        self.assertFalse(applier.is_installed(mod, self.settings))
        self.assertEqual(applier.plan(set(), self.all_mods(), self.settings), [])
        self.assertEqual(applier.pending_from_journal(self.settings), [])

    def test_orig_index_is_kept_once(self):
        self.pack(ODD, ROSTER, MANIFEST)
        first = self.tsv.read_bytes()
        self.apply([("install", ODD)])
        self.apply([("uninstall", ODD)])
        self.tsv.write_bytes(first.replace(b"106\t", b"107\t"))
        self.apply([("install", ODD)])
        self.assertEqual((self.tsv.parent / "romfs_list.tsv.orig").read_bytes(), first)

    def test_an_updated_pack_replaces_its_old_version(self):
        folder = self.pack(ODD, ROSTER, MANIFEST)
        before = self.snapshot()
        self.apply([("install", ODD)])
        (folder / "romfs" / PLAYERS).write_bytes(b"rosters after the trade deadline")
        self.assertEqual(applier.plan({ODD}, self.all_mods(), self.settings), [("install", ODD)])
        self.apply([("install", ODD)])
        self.assertEqual((self.romfs / PLAYERS).read_bytes(), b"rosters after the trade deadline")
        self.assertEqual(self.tsv_sizes()["/" + PLAYERS], len(b"rosters after the trade deadline"))
        self.assertTrue(applier.is_installed(self.mod(ODD), self.settings))
        self.apply([("uninstall", ODD)])
        after = self.snapshot()
        after.pop("romfs_list.tsv.orig")
        self.assertEqual(after, before)

    def test_status_hashes_each_file_once_while_it_is_unchanged(self):
        self.pack(ODD, ROSTER, MANIFEST)
        self.apply([("install", ODD)])
        mod = self.mod(ODD)
        real = packs._hash_file
        with mock.patch("app.packs._hash_file", side_effect=real) as hashed:
            self.assertTrue(applier.is_installed(mod, self.settings))
            first = hashed.call_count
            self.assertTrue(applier.is_installed(mod, self.settings))
            self.assertEqual(hashed.call_count, first)
            (self.romfs / PLAYERS).write_bytes(b"x" * 5)
            with self.assertRaises(applier.StepFailed):
                applier.is_installed(mod, self.settings)
            self.assertEqual(hashed.call_count, first + 1)


class RefusalTests(PackFixture):
    def test_a_path_the_game_does_not_have_is_refused(self):
        self.pack(ODD, dict(ROSTER, **{"FRONTEND/STATS/NEW.BIN": b"new"}), MANIFEST)
        before = self.snapshot()
        with self.assertRaises(applier.StepFailed) as caught:
            self.apply([("install", ODD)])
        text = str(caught.exception)
        self.assertIn("FRONTEND/STATS/NEW.BIN", text)
        self.assertIn(ODD, text)
        self.assertIn("only replace", text)
        self.assertEqual(self.snapshot(), before)
        self.assertFalse((self.game / "mod-backups").exists())
        self.assertEqual(self.journal()[-1]["status"], "failed")
        with self.assertRaisesRegex(applier.StepFailed, "NEW.BIN"):   # its status says so too
            applier.is_installed(self.mod(ODD), self.settings)

    def test_a_switched_off_pack_never_stops_play(self):
        self.pack(ODD, {"FRONTEND/STATS/NEW.BIN": b"new"}, MANIFEST)
        self.assertEqual(applier.plan(set(), self.all_mods(), self.settings), [])

    def test_two_selected_packs_replacing_one_file_refuse_play(self):
        self.pack(ODD, ROSTER, MANIFEST)
        self.pack("other", {PLAYERS.lower(): b"other rosters"}, {"name": "Other Rosters"})
        self.pack("textures", {OTHER: b"tex"}, {"name": "Textures"})
        all_mods = self.all_mods()
        text = packs.clash({ODD, "other", "textures"}, all_mods)
        self.assertIn(ODD, text)
        self.assertIn("Other Rosters", text)
        self.assertIn(PLAYERS, text)
        self.assertIsNone(packs.clash({ODD, "textures"}, all_mods))
        self.assertIsNone(packs.clash({"other"}, all_mods))

        before = self.snapshot()
        session = launcher.Session()
        launcher.play({ODD, "other"}, self.settings, session)
        snap = session.snapshot()
        self.assertEqual(snap["status"], "error")
        self.assertEqual(snap["message"], text if "\n" not in text else text.splitlines()[0])
        self.assertEqual(self.snapshot(), before)

    def test_a_pack_cannot_go_on_over_another_packs_backup(self):
        self.pack(ODD, ROSTER, MANIFEST)
        self.pack("other", {PLAYERS: b"other rosters"}, {"name": "Other Rosters"})
        self.apply([("install", ODD)])
        installed = self.snapshot()
        with self.assertRaises(applier.StepFailed) as caught:
            self.apply([("install", "other")])
        text = str(caught.exception)
        self.assertIn("Other Rosters", text)
        self.assertIn(ODD, text)
        self.assertIn(PLAYERS, text)
        self.assertEqual(self.snapshot(), installed)
        self.assertFalse(self.backups("other").exists())

    def test_a_game_file_someone_else_changed_is_a_plain_error_and_kept(self):
        self.pack(ODD, ROSTER, MANIFEST)
        self.apply([("install", ODD)])
        (self.romfs / TEAMS).write_bytes(b"edited in a roster editor")
        mod = self.mod(ODD)
        with self.assertRaises(applier.StepFailed) as caught:
            applier.is_installed(mod, self.settings)
        self.assertIn(TEAMS, str(caught.exception))
        self.assertNotIn("see Builds & Logs", str(caught.exception))
        with self.assertRaisesRegex(applier.StepFailed, TEAMS):
            applier.plan(set(), self.all_mods(), self.settings)
        for step in ("uninstall", "install"):
            with self.subTest(step=step), self.assertRaisesRegex(applier.StepFailed, TEAMS):
                self.apply([(step, ODD)])
            self.assertEqual((self.romfs / TEAMS).read_bytes(), b"edited in a roster editor")
            self.assertEqual((self.romfs / PLAYERS).read_bytes(), ROSTER[PLAYERS])
            self.assertEqual((self.backups() / "romfs" / TEAMS).read_bytes(), GAME_FILES[TEAMS])

    def test_a_damaged_backup_is_never_restored(self):
        self.pack(ODD, ROSTER, MANIFEST)
        self.apply([("install", ODD)])
        (self.backups() / "romfs" / PLAYERS).write_bytes(b"not the original")
        with self.assertRaisesRegex(applier.StepFailed, PLAYERS):
            self.apply([("uninstall", ODD)])
        self.assertEqual((self.romfs / PLAYERS).read_bytes(), ROSTER[PLAYERS])
        self.assertEqual((self.romfs / TEAMS).read_bytes(), ROSTER[TEAMS])


class JournalTests(PackFixture):
    def test_an_interrupted_install_is_redone(self):
        self.pack(ODD, ROSTER, MANIFEST)
        before = self.snapshot()
        real, calls = packs._put, []

        def cut(src, dest, **kw):   # 1, 2: the originals backed up; 3, 4: the pack's files copied in
            calls.append(dest)
            if len(calls) == 4:
                raise KeyboardInterrupt("power cut")   # not an error the step catches: the step stays "running"
            real(src, dest, **kw)

        with mock.patch("app.packs._put", side_effect=cut), self.assertRaises(KeyboardInterrupt):
            self.apply([("install", ODD)])
        self.assertEqual(self.journal()[-1]["status"], "running")
        self.assertEqual((self.romfs / PLAYERS).read_bytes(), ROSTER[PLAYERS])   # stopped half-way
        self.assertEqual((self.romfs / TEAMS).read_bytes(), GAME_FILES[TEAMS])
        self.assertTrue((self.backups() / "record.json").exists())
        self.assertEqual(applier.pending_from_journal(self.settings), [("install", ODD)])
        self.assertEqual(applier.plan({ODD}, self.all_mods(), self.settings), [("install", ODD)])
        self.apply(applier.plan({ODD}, self.all_mods(), self.settings))
        self.assertEqual(applier.pending_from_journal(self.settings), [])
        self.assertTrue(applier.is_installed(self.mod(ODD), self.settings))
        for rel, data in ROSTER.items():
            self.assertEqual((self.backups() / "romfs" / rel).read_bytes(), GAME_FILES[rel])
        self.apply([("uninstall", ODD)])
        after = self.snapshot()
        after.pop("romfs_list.tsv.orig")
        self.assertEqual(after, before)

    def test_an_interrupted_install_switched_off_is_taken_out(self):
        self.pack(ODD, ROSTER, MANIFEST)
        before = self.snapshot()
        real, calls = packs._put, []

        def cut(src, dest, **kw):
            calls.append(dest)
            if len(calls) == 2:
                raise KeyboardInterrupt("power cut")
            real(src, dest, **kw)

        with mock.patch("app.packs._put", side_effect=cut), self.assertRaises(KeyboardInterrupt):
            self.apply([("install", ODD)])
        self.assertEqual(applier.plan(set(), self.all_mods(), self.settings), [("uninstall", ODD)])
        self.apply([("uninstall", ODD)])
        after = self.snapshot()
        after.pop("romfs_list.tsv.orig", None)
        self.assertEqual(after, before)
        self.assertFalse(self.backups().exists())

    def test_an_interrupted_uninstall_is_redone(self):
        self.pack(ODD, ROSTER, MANIFEST)
        before = self.snapshot()
        self.apply([("install", ODD)])
        real, calls = packs._put, []

        def cut(src, dest, **kw):
            calls.append(dest)
            if len(calls) == 2:
                raise KeyboardInterrupt("power cut")
            real(src, dest, **kw)

        with mock.patch("app.packs._put", side_effect=cut), self.assertRaises(KeyboardInterrupt):
            self.apply([("uninstall", ODD)])
        self.assertEqual(applier.pending_from_journal(self.settings), [("uninstall", ODD)])
        self.assertEqual(applier.plan(set(), self.all_mods(), self.settings), [("uninstall", ODD)])
        self.apply(applier.plan(set(), self.all_mods(), self.settings))
        after = self.snapshot()
        after.pop("romfs_list.tsv.orig")
        self.assertEqual(after, before)
        self.assertFalse(self.backups().exists())


class OddNameServerTests(PackFixture):
    """The folder name is the mod id, spaces, "+" and parentheses included."""

    def setUp(self):
        super().setUp()
        folder = self.pack(ODD, ROSTER, dict(MANIFEST, art="thumb.png", card="card.png"))
        (folder / "thumb.png").write_bytes(b"\x89PNG thumb")
        (folder / "card.png").write_bytes(b"\x89PNG card")
        self.pack("other", {PLAYERS: b"other rosters"}, {"name": "Other Rosters"})
        patches = [mock.patch("app.builder.state", return_value={"exe": None, "built_from": None,
                                                                   "needed": {}, "up_to_date": False}),
                   mock.patch("app.actions.open_folder")]
        for p in patches:
            self.opened = p.start()
            self.addCleanup(p.stop)
        self.app = server.App(self.settings, self.settings.state / "settings.json")
        self.httpd = server.make_server(self.app, 0)
        self.base = f"http://127.0.0.1:{self.httpd.server_address[1]}"
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        self.addCleanup(self.httpd.server_close)
        self.addCleanup(self.httpd.shutdown)

    def request(self, path, body=None):
        data = None if body is None else json.dumps(body).encode()
        req = urllib.request.Request(self.base + path, data=data, method="GET" if body is None else "POST",
                                     headers={} if body is None else {"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=10) as resp:
                return resp.status, resp.read()
        except urllib.error.HTTPError as err:
            with err:
                return err.code, err.read()

    def state(self, refresh=False):
        code, body = self.request("/api/state" + ("?refresh=1" if refresh else ""))
        self.assertEqual(code, 200)
        return json.loads(body)

    def test_the_odd_id_survives_selection_urls_and_state(self):
        quoted = urllib.parse.quote(ODD, safe="")
        code, _ = self.request("/api/select", {"id": "other", "on": False})
        self.assertEqual(code, 200)
        selection = json.loads((self.settings.state / "selection.json").read_text(encoding="utf-8"))
        self.assertEqual(selection, [ODD])
        row = next(m for m in self.state(refresh=True)["mods"] if m["id"] == ODD)
        self.assertEqual(row["name"], ODD)
        self.assertTrue(row["on"])
        self.assertTrue(row["has_files"])
        self.assertEqual(row["version"], "2.1")
        self.assertIs(row["installed"], False)
        self.assertIsNone(row["status_error"])
        self.assertEqual(row["art_url"], "/modart/" + quoted)
        self.assertEqual(row["card_url"], "/modcard/" + quoted)
        self.assertEqual(self.request(row["art_url"]), (200, b"\x89PNG thumb"))
        self.assertEqual(self.request(row["card_url"]), (200, b"\x89PNG card"))
        code, _ = self.request("/api/open", {"what": "mod:" + ODD})
        self.assertEqual(code, 200)
        self.opened.assert_called_once_with(self.settings.mods / ODD)
        code, _ = self.request("/api/select", {"id": ODD, "on": False})
        self.assertEqual(code, 200)
        self.assertEqual(json.loads((self.settings.state / "selection.json").read_text(encoding="utf-8")), [])

    def test_state_blocks_play_while_two_selected_packs_clash(self):
        body = self.state()
        self.assertIn("Other Rosters", body["play_block"])
        self.assertIn(PLAYERS, body["play_block"])
        self.request("/api/select", {"id": "other", "on": False})
        self.assertIsNone(self.state()["play_block"])

    def test_status_error_names_the_changed_file(self):
        self.request("/api/select", {"id": "other", "on": False})
        self.apply([("install", ODD)])
        self.assertIs(next(m for m in self.state(refresh=True)["mods"] if m["id"] == ODD)["installed"], True)
        (self.romfs / PLAYERS).write_bytes(b"someone else")
        row = next(m for m in self.state(refresh=True)["mods"] if m["id"] == ODD)
        self.assertIsNone(row["installed"])
        self.assertIn(PLAYERS, row["status_error"])


class ReviewFixTests(PackFixture):
    """The review of the first version: packs write into the real game folder."""

    def without_orig(self) -> dict:
        after = self.snapshot()
        after.pop("romfs_list.tsv.orig", None)
        return after

    def test_install_never_overwrites_the_only_good_original(self):
        # the reviewer's probe: on, PLAYERS put back by hand, its backup damaged, on again
        self.pack(ODD, ROSTER, MANIFEST)
        self.apply([("install", ODD)])
        (self.romfs / PLAYERS).write_bytes(GAME_FILES[PLAYERS])
        (self.backups() / "romfs" / PLAYERS).write_bytes(b"damaged backup!!")
        with self.assertRaisesRegex(applier.StepFailed, "backup of " + PLAYERS) as caught:
            self.apply([("install", ODD)])
        self.assertIn("Nothing in the game was changed", str(caught.exception))
        self.assertEqual((self.romfs / PLAYERS).read_bytes(), GAME_FILES[PLAYERS])

    def test_a_pack_that_gained_a_file_the_game_lacks_can_still_go_off(self):
        folder = self.pack(ODD, ROSTER, MANIFEST)
        before = self.snapshot()
        self.apply([("install", ODD)])
        (folder / "romfs" / "FRONTEND/STATS/NEW.BIN").write_bytes(b"v2.2 adds a file")   # v2.2 unzipped over v2.1
        with self.assertRaisesRegex(applier.StepFailed, "has no file FRONTEND/STATS/NEW.BIN"):
            applier.is_installed(self.mod(ODD), self.settings)
        with self.assertRaisesRegex(applier.StepFailed, "has no file FRONTEND/STATS/NEW.BIN"):
            applier.plan({ODD}, self.all_mods(), self.settings)
        self.assertEqual(applier.plan(set(), self.all_mods(), self.settings), [("uninstall", ODD)])
        self.apply([("uninstall", ODD)])
        self.assertEqual(self.without_orig(), before)
        self.assertFalse(self.backups().exists())

    def test_a_lost_record_never_costs_an_original(self):
        self.pack(ODD, ROSTER, MANIFEST)
        self.apply([("install", ODD)])
        (self.backups() / "record.json").unlink()
        installed = self.snapshot()
        self.assertIs(applier.is_installed(self.mod(ODD), self.settings), False)
        for step in ("install", "uninstall"):
            with self.subTest(step=step):
                with self.assertRaises(applier.StepFailed) as caught:
                    self.apply([(step, ODD)])
                self.assertIn("cannot tell which one is the original", str(caught.exception))
                self.assertEqual(self.snapshot(), installed)
                for rel in ROSTER:
                    self.assertEqual((self.backups() / "romfs" / rel).read_bytes(), GAME_FILES[rel])
                self.assertEqual(self.journal()[-1]["status"], "failed")

    def test_backups_made_before_the_record_are_tidied_when_they_match(self):
        self.pack(ODD, ROSTER, MANIFEST)
        before = self.snapshot()
        with mock.patch("app.packs._write_record", side_effect=KeyboardInterrupt("power cut")), \
                self.assertRaises(KeyboardInterrupt):
            self.apply([("install", ODD)])
        self.assertTrue((self.backups() / "romfs" / PLAYERS).exists())
        self.assertFalse((self.backups() / "record.json").exists())
        self.assertEqual(applier.plan(set(), self.all_mods(), self.settings), [("uninstall", ODD)])
        self.apply([("uninstall", ODD)])
        self.assertFalse(self.backups().exists())
        self.assertEqual(self.without_orig(), before)

    def test_an_older_version_has_its_own_status_and_play_updates_it(self):
        folder = self.pack(ODD, ROSTER, MANIFEST)
        before = self.snapshot()
        self.apply([("install", ODD)])
        (folder / "romfs" / PLAYERS).write_bytes(b"rosters after the trade deadline")   # changed
        (folder / "romfs" / TEAMS).unlink()                                              # dropped
        (folder / "romfs" / OTHER).parent.mkdir(parents=True, exist_ok=True)
        (folder / "romfs" / OTHER).write_bytes(b"gained in v2.2")                        # gained
        with self.assertRaises(applier.PackNote) as caught:
            applier.is_installed(self.mod(ODD), self.settings)
        self.assertEqual(caught.exception.kind, "older")
        self.assertIn("older version", str(caught.exception))
        self.assertEqual(applier.plan({ODD}, self.all_mods(), self.settings), [("install", ODD)])
        self.apply([("install", ODD)])
        self.assertEqual((self.romfs / PLAYERS).read_bytes(), b"rosters after the trade deadline")
        self.assertEqual((self.romfs / TEAMS).read_bytes(), GAME_FILES[TEAMS])
        self.assertEqual((self.romfs / OTHER).read_bytes(), b"gained in v2.2")
        self.assertEqual(sorted(p.relative_to(self.backups() / "romfs").as_posix()
                                for p in (self.backups() / "romfs").rglob("*") if p.is_file()),
                         sorted([PLAYERS, OTHER]))
        self.assertEqual(self.tsv_sizes()["/" + TEAMS], len(GAME_FILES[TEAMS]))
        self.assertTrue(applier.is_installed(self.mod(ODD), self.settings))
        self.apply([("uninstall", ODD)])
        self.assertEqual(self.without_orig(), before)

    def test_a_partly_installed_pack_has_its_own_status(self):
        self.pack(ODD, ROSTER, MANIFEST)
        self.apply([("install", ODD)])
        (self.romfs / TEAMS).write_bytes(GAME_FILES[TEAMS])   # as an uninstall stopped half-way leaves it
        with self.assertRaises(applier.PackNote) as caught:
            applier.is_installed(self.mod(ODD), self.settings)
        self.assertEqual(caught.exception.kind, "partly")

    def test_status_notes_reach_the_page(self):
        folder = self.pack(ODD, ROSTER, MANIFEST)
        self.apply([("install", ODD)])
        (folder / "romfs" / PLAYERS).write_bytes(b"rosters after the trade deadline")
        app = server.App(self.settings, self.settings.state / "settings.json")
        with mock.patch("app.builder.state", return_value={}):
            row = next(m for m in app.state(refresh=True)["mods"] if m["id"] == ODD)
        self.assertEqual(row["status_note"], "older")
        self.assertIsNone(row["status_error"])
        self.assertIsNone(row["installed"])

    def test_only_backups_and_the_record_are_flushed_to_disk(self):
        self.pack(ODD, ROSTER, MANIFEST)
        real, puts = packs._put, []

        def put(src, dest, durable=False):
            puts.append((Path(dest), durable))
            real(src, dest, durable)

        with mock.patch("app.packs._put", side_effect=put), \
                mock.patch("app.packs.os.fsync", wraps=packs.os.fsync) as fsync:
            self.apply([("install", ODD)])
        backups = [d for dest, d in puts if dest.is_relative_to(self.game / "mod-backups")]
        game = [d for dest, d in puts if dest.is_relative_to(self.romfs)]
        self.assertEqual(backups, [True] * len(ROSTER))
        self.assertEqual(game, [False] * len(ROSTER))
        # the backups, the index's original, and record.json written twice
        self.assertEqual(fsync.call_count, len(ROSTER) + 1 + 2)

    def test_record_paths_outside_the_romfs_are_refused(self):
        self.pack(ODD, ROSTER, MANIFEST)
        self.apply([("install", ODD)])
        record_path = self.backups() / "record.json"
        good = record_path.read_text(encoding="utf-8")
        outside = self.game / "game" / "outside.bin"
        outside.write_bytes(b"not a romfs file")
        for bad in ("../outside.bin", str(outside), "/FRONTEND/X.BIN", "FRONTEND/../../outside.bin"):
            with self.subTest(bad=bad):
                record = json.loads(good)
                record["files"].append({"path": bad, "original": "0" * 64, "pack": "1" * 64})
                record_path.write_text(json.dumps(record), encoding="utf-8")
                with self.assertRaisesRegex(applier.StepFailed, "damaged"):
                    applier.is_installed(self.mod(ODD), self.settings)
                with self.assertRaisesRegex(applier.StepFailed, "damaged"):
                    self.apply([("uninstall", ODD)])
                self.assertEqual(outside.read_bytes(), b"not a romfs file")
                self.assertEqual((self.romfs / PLAYERS).read_bytes(), ROSTER[PLAYERS])

    def test_an_index_that_is_not_text_is_a_plain_failure(self):
        self.pack(ODD, ROSTER, MANIFEST)
        self.tsv.write_bytes(b"\xff\xfe\x00garbage")
        with self.assertRaisesRegex(applier.StepFailed, "not readable text"):
            self.apply([("install", ODD)])
        self.assertEqual(self.journal()[-1]["status"], "failed")
        self.assertEqual(applier.pending_from_journal(self.settings), [("install", ODD)])

    def test_a_read_only_game_file_is_a_plain_failure_and_nothing_is_half_written(self):
        self.pack(ODD, ROSTER, MANIFEST)
        before = self.snapshot()
        target = self.romfs / TEAMS
        os.chmod(target, stat.S_IREAD)
        self.addCleanup(os.chmod, target, stat.S_IREAD | stat.S_IWRITE)
        with self.assertRaises(applier.StepFailed) as caught:
            self.apply([("install", ODD)])
        text = str(caught.exception)
        self.assertIn(str(target), text)
        self.assertIn("read-only", text)
        self.assertNotIn("Traceback", text)
        self.assertEqual(target.read_bytes(), GAME_FILES[TEAMS])
        self.assertEqual(list(self.game.rglob("*.modtmp")), [])
        self.assertEqual(self.journal()[-1]["status"], "failed")
        os.chmod(target, stat.S_IREAD | stat.S_IWRITE)   # the user clears it; the next Play finishes the job
        self.apply(applier.plan({ODD}, self.all_mods(), self.settings))
        self.assertTrue(applier.is_installed(self.mod(ODD), self.settings))
        self.apply([("uninstall", ODD)])
        self.assertEqual(self.without_orig(), before)

    def test_an_lf_only_index_stays_lf(self):
        lines = self.tsv.read_bytes().replace(b"\r\n", b"\n")
        self.tsv.write_bytes(lines)
        self.pack(ODD, ROSTER, MANIFEST)
        before = self.snapshot()
        self.apply([("install", ODD)])
        self.assertNotIn(b"\r", self.tsv.read_bytes())
        self.assertEqual(self.tsv_sizes()["/" + PLAYERS], len(ROSTER[PLAYERS]))
        self.apply([("uninstall", ODD)])
        self.assertEqual(self.without_orig(), before)

    def test_nothing_is_hashed_while_a_pack_is_off(self):
        self.pack(ODD, ROSTER, MANIFEST)
        app = server.App(self.settings, self.settings.state / "settings.json")
        with mock.patch("app.packs._hash_file", side_effect=AssertionError("hashed")) as hashed, \
                mock.patch("app.builder.state", return_value={}):
            self.assertIs(applier.is_installed(self.mod(ODD), self.settings), False)
            self.assertEqual(applier.plan(set(), self.all_mods(), self.settings), [])
            self.assertEqual(applier.plan({ODD}, self.all_mods(), self.settings), [("install", ODD)])
            self.assertIsNone(packs.clash({ODD}, self.all_mods()))
            app.state(refresh=True)
        self.assertEqual(hashed.call_count, 0)


class PlayerModeTests(PackFixture):
    """A release copy (release.json beside the manager, no Fastball clone): recognise, on, off."""

    INFO = {"repo": "owner/name", "tag": "2026.11.3", "fastball": "0.2.1+74d3f93"}

    def test_recognise_on_off(self):
        self.pack(ODD, ROSTER, MANIFEST)
        before = self.snapshot()
        self.assertIsNone(self.settings.recomp)
        patches = [mock.patch("app.releases.release_info", return_value=self.INFO),
                   mock.patch("app.builder.state", return_value={}),
                   mock.patch("app.launcher._run_game", return_value=0)]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        app = server.App(self.settings, self.settings.state / "settings.json")
        state = app.state(refresh=True)
        self.assertEqual(state["mode"], "player")
        row = next(m for m in state["mods"] if m["id"] == ODD)
        self.assertTrue(row["has_files"])
        self.assertEqual(row["version"], "2.1")

        session = launcher.Session()
        launcher.play({ODD}, self.settings, session)
        self.assertEqual(session.snapshot()["status"], "idle", session.snapshot()["log"])
        for rel, data in ROSTER.items():
            self.assertEqual((self.romfs / rel).read_bytes(), data)
        self.assertIs(next(m for m in app.state(refresh=True)["mods"] if m["id"] == ODD)["installed"], True)

        launcher.play(set(), self.settings, session)
        self.assertEqual(session.snapshot()["status"], "idle", session.snapshot()["log"])
        after = self.snapshot()
        after.pop("romfs_list.tsv.orig")
        self.assertEqual(after, before)
        self.assertFalse(self.backups().exists())


class ReReviewTests(PackFixture):
    """The second review: an update's index through a crash, a stray backup's advice, a gained file while off."""

    def test_an_update_that_drops_a_file_keeps_the_index_right_through_a_crash(self):
        folder = self.pack(ODD, ROSTER, MANIFEST)
        before = self.snapshot()
        self.apply([("install", ODD)])
        (folder / "romfs" / TEAMS).unlink()   # the new version no longer replaces TEAMS
        real = packs._write_record

        def crash_after(settings, mod, entries):   # the final record is on disk, then the power goes
            real(settings, mod, entries)
            raise KeyboardInterrupt("power cut")

        with mock.patch("app.packs._write_record", side_effect=crash_after), \
                self.assertRaises(KeyboardInterrupt):
            self.apply([("install", ODD)])
        self.apply(applier.plan({ODD}, self.all_mods(), self.settings))
        self.assertEqual((self.romfs / TEAMS).read_bytes(), GAME_FILES[TEAMS])
        self.assertEqual(self.tsv_sizes()["/" + TEAMS], len(GAME_FILES[TEAMS]))
        self.assertTrue(applier.is_installed(self.mod(ODD), self.settings))
        self.apply([("uninstall", ODD)])
        after = self.snapshot()
        after.pop("romfs_list.tsv.orig")
        self.assertEqual(after, before)

    def test_a_stray_backup_beside_a_record_names_the_file_not_the_folder(self):
        folder = self.pack(ODD, ROSTER, MANIFEST)
        self.apply([("install", ODD)])
        stray = self.backups() / "romfs" / OTHER
        stray.parent.mkdir(parents=True, exist_ok=True)
        stray.write_bytes(b"stray backup")
        (folder / "romfs" / OTHER).parent.mkdir(parents=True, exist_ok=True)
        (folder / "romfs" / OTHER).write_bytes(b"gained in v2.2")
        installed = self.snapshot()
        with self.assertRaises(applier.StepFailed) as caught:
            self.apply([("install", ODD)])
        text = str(caught.exception)
        self.assertIn(str(stray), text)
        self.assertNotIn(f"then delete {self.backups()}.", text)
        self.assertEqual(self.snapshot(), installed)
        self.assertTrue((self.backups() / "record.json").exists())

    def test_a_lost_record_still_gets_the_folder_advice(self):
        self.pack(ODD, ROSTER, MANIFEST)
        self.apply([("install", ODD)])
        (self.backups() / "record.json").unlink()
        with self.assertRaisesRegex(applier.StepFailed, "then delete .*" + "Nov 23 2026\\)\\.$"):
            self.apply([("install", ODD)])

    def test_an_off_pack_that_gained_a_file_the_game_lacks_is_a_takes_it_out_note(self):
        folder = self.pack(ODD, ROSTER, MANIFEST)
        self.apply([("install", ODD)])
        (folder / "romfs" / "FRONTEND/STATS/NEW.BIN").write_bytes(b"v2.2 adds a file")
        with self.assertRaises(applier.PackNote) as caught:
            applier.is_installed(self.mod(ODD), self.settings)
        self.assertEqual(caught.exception.kind, "missing")
        app = server.App(self.settings, self.settings.state / "settings.json")
        with mock.patch("app.builder.state", return_value={}):
            app.select({"id": ODD, "on": False})
            row = next(m for m in app.state(refresh=True)["mods"] if m["id"] == ODD)
            self.assertEqual(row["status_note"], "older")   # page: "... — the next Play takes it out"
            self.assertIsNone(row["status_error"])
            app.select({"id": ODD, "on": True})
            row = next(m for m in app.state(refresh=True)["mods"] if m["id"] == ODD)
            self.assertIsNone(row["status_note"])
            self.assertIn("has no file FRONTEND/STATS/NEW.BIN", row["status_error"])


if __name__ == "__main__":
    unittest.main()
