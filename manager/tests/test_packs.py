"""Game-file packs: a mod folder holding replacement game files under romfs\\ (rosters, textures)."""
import json
import os
import stat
import threading
import unittest
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from unittest import mock

from app import applier, config, launcher, layer, mods, packs, server

from tests.fixtures import (GAME_FILES, MANIFEST, ODD, OTHER, PLAYERS, ROSTER, TEAMS,  # noqa: F401
                            PackFixture)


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

    def test_a_mod_with_textures_or_rosters_but_no_files_steps_is_a_layer_mod(self):
        for part in ("textures", "rosters", "layouts"):
            with self.subTest(part=part):
                self.pack("m_" + part, {"x.bin": b"x"}, {"name": part}, sub=part)
                mod = self.mod("m_" + part)
                self.assertTrue(mod.has_files)
                self.assertTrue(mods.is_layer_mod(mod))
        self.pack("scripted", ROSTER, {"name": "S", "files": {"cwd": "{mod}", "install": ["x"]}})
        self.assertFalse(mods.is_layer_mod(self.mod("scripted")))
        self.pack("plain", {}, {"name": "Plain", "runtime": {"branch": "b"}})
        self.assertFalse(mods.is_layer_mod(self.mod("plain")))

    def test_touches_is_a_list_of_game_paths(self):
        self.pack("t", {}, {"name": "T", "runtime": {"branch": "b"}, "touches": [PLAYERS]})
        self.assertEqual(self.mod("t").touches, [PLAYERS])
        self.pack("u", {}, {"name": "U", "runtime": {"branch": "b"}})
        self.assertEqual(self.mod("u").touches, [])
        self.pack("bad", {}, {"name": "B", "touches": "FRONTEND/STATS/PLAYERS.BIN"})
        with self.assertRaisesRegex(mods.ManifestError, "touches"):
            self.all_mods()


class RoundTripTests(PackFixture):
    def test_on_then_off_restores_every_byte(self):
        self.pack(ODD, ROSTER, MANIFEST)
        before = self.snapshot()
        mod = self.mod(ODD)
        self.assertFalse(applier.is_installed(mod, self.settings))
        self.assertEqual(applier.plan({ODD}, self.all_mods(), self.settings), [("sync", "layer")])

        self.go({ODD})
        for rel, data in ROSTER.items():
            self.assertEqual((self.romfs / rel).read_bytes(), data)
            self.assertEqual((self.backups() / "romfs" / rel).read_bytes(), GAME_FILES[rel])
        self.assertEqual((self.romfs / OTHER).read_bytes(), GAME_FILES[OTHER])
        record = json.loads((self.backups() / "layer.json").read_text(encoding="utf-8"))
        self.assertEqual(sorted(e["path"] for e in record["files"].values()), sorted(ROSTER))
        entry = record["files"][PLAYERS]
        self.assertEqual(entry["original"], packs.sha256_bytes(GAME_FILES[PLAYERS]))
        self.assertEqual(entry["built"], packs.sha256_bytes(ROSTER[PLAYERS]))
        sizes = self.tsv_sizes()
        self.assertEqual(sizes["/" + PLAYERS], len(ROSTER[PLAYERS]))
        self.assertEqual(sizes["/" + TEAMS], len(ROSTER[TEAMS]))
        self.assertEqual(sizes["/" + OTHER], len(GAME_FILES[OTHER]))
        self.assertEqual((self.tsv.parent / "romfs_list.tsv.orig").read_bytes(), before["romfs_list.tsv"])
        self.assertTrue(self.tsv.read_bytes().endswith(b"\r\n"))
        self.assertTrue(applier.is_installed(mod, self.settings))
        self.assertEqual(applier.plan({ODD}, self.all_mods(), self.settings), [])
        self.assertEqual(applier.plan(set(), self.all_mods(), self.settings), [("sync", "layer")])
        self.assertEqual(self.journal()[-1], {"step": ["sync", "layer"], "status": "done",
                                              "output": self.journal()[-1]["output"]})

        self.go(set())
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
        self.go({ODD})
        self.go(set())
        self.tsv.write_bytes(first.replace(b"106\t", b"107\t"))
        self.go({ODD})
        self.assertEqual((self.tsv.parent / "romfs_list.tsv.orig").read_bytes(), first)

    def test_an_updated_pack_replaces_its_old_version(self):
        folder = self.pack(ODD, ROSTER, MANIFEST)
        before = self.snapshot()
        self.go({ODD})
        (folder / "romfs" / PLAYERS).write_bytes(b"rosters after the trade deadline")
        self.assertEqual(applier.plan({ODD}, self.all_mods(), self.settings), [("sync", "layer")])
        self.go({ODD})
        self.assertEqual((self.romfs / PLAYERS).read_bytes(), b"rosters after the trade deadline")
        self.assertEqual(self.tsv_sizes()["/" + PLAYERS], len(b"rosters after the trade deadline"))
        self.assertTrue(applier.is_installed(self.mod(ODD), self.settings))
        self.go(set())
        after = self.snapshot()
        after.pop("romfs_list.tsv.orig")
        self.assertEqual(after, before)

    def test_status_hashes_each_file_once_while_it_is_unchanged(self):
        self.pack(ODD, ROSTER, MANIFEST)
        self.go({ODD})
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
            applier.plan({ODD}, self.all_mods(), self.settings)
        text = str(caught.exception)
        self.assertIn("FRONTEND/STATS/NEW.BIN", text)
        self.assertIn(ODD, text)
        self.assertIn("only replace", text)
        with self.assertRaisesRegex(applier.StepFailed, "NEW.BIN"):   # its status says so too
            applier.is_installed(self.mod(ODD), self.settings)
        with self.assertRaisesRegex(applier.StepFailed, "NEW.BIN"):   # and so does the step itself
            self.apply([("sync", "layer")], {ODD})
        self.assertEqual(self.snapshot(), before)
        self.assertFalse((self.game / "mod-backups").exists())
        self.assertEqual(self.journal()[-1]["status"], "failed")

    def test_a_switched_off_pack_never_stops_play(self):
        self.pack(ODD, {"FRONTEND/STATS/NEW.BIN": b"new"}, MANIFEST)
        self.assertEqual(applier.plan(set(), self.all_mods(), self.settings), [])

    def test_two_packs_same_file_later_wins_no_refusal(self):
        self.pack(ODD, ROSTER, MANIFEST)
        self.pack("other", {PLAYERS.lower(): b"other rosters"}, {"name": "Other Rosters"})
        before = self.snapshot()
        self.assertIsNone(launcher.layer_block({ODD, "other"}, self.all_mods(), self.settings))
        session = launcher.Session()
        launcher.apply_only({ODD, "other"}, self.settings, session)
        self.assertEqual((self.romfs / PLAYERS).read_bytes(), b"other rosters")   # "other" is lower in the list
        self.assertEqual((self.romfs / TEAMS).read_bytes(), ROSTER[TEAMS])
        launcher.apply_only({ODD}, self.settings, session)
        self.assertEqual((self.romfs / PLAYERS).read_bytes(), ROSTER[PLAYERS])
        launcher.apply_only(set(), self.settings, session)
        after = self.snapshot()
        after.pop("romfs_list.tsv.orig")
        self.assertEqual(after, before)

    @mock.patch.object(mods, "SUPPORTED_LAYER_PARTS", {"textures", "rosters", "layouts"})
    def test_blocked_mod_cannot_be_switched_on(self):
        self.pack("tex", {"x.patch": b""}, {"name": "Tex"}, sub="code")   # blocked while code is unsupported
        self.pack("_old", ROSTER, {"name": "Old"})
        app = server.App(self.settings, self.settings.state / "settings.json")
        for mod_id, words in (("tex", "code mods"), ("_old", "never")):
            with self.subTest(mod=mod_id):
                with self.assertRaisesRegex(server.BadRequest, words):
                    app.select({"id": mod_id, "on": True})
                app.select({"id": mod_id, "on": False})   # switching off is always fine
        self.assertEqual(mods.unavailable_reason(self.mod("tex")), mods.blocked_reason(self.mod("tex")))
        self.assertIn("code mods", launcher.layer_block({"tex"}, self.all_mods(), self.settings))
        self.assertIn("never", launcher.layer_block({"_old"}, self.all_mods(), self.settings))

    def test_touches_overlap_refuses_play(self):
        self.pack(ODD, ROSTER, MANIFEST)
        self.pack("script", {}, {"name": "Script Mod", "runtime": {"branch": "b"},
                                 "touches": [PLAYERS.lower()]})
        text = launcher.layer_block({ODD, "script"}, self.all_mods(), self.settings)
        self.assertEqual(text, f"Script Mod and {ODD} both change {PLAYERS.lower()}; "
                               "switch one of them off.")
        self.assertIsNone(launcher.layer_block({"script"}, self.all_mods(), self.settings))
        self.assertIsNone(launcher.layer_block({ODD}, self.all_mods(), self.settings))
        before = self.snapshot()
        session = launcher.Session()
        launcher.play({ODD, "script"}, self.settings, session)
        snap = session.snapshot()
        self.assertEqual((snap["status"], snap["message"]), ("error", text))
        self.assertEqual(self.snapshot(), before)

    def test_a_game_file_someone_else_changed_is_a_plain_error_and_kept(self):
        self.pack(ODD, ROSTER, MANIFEST)
        self.go({ODD})
        (self.romfs / TEAMS).write_bytes(b"edited in a roster editor")
        mod = self.mod(ODD)
        with self.assertRaises(applier.StepFailed) as caught:
            applier.is_installed(mod, self.settings)
        self.assertIn(TEAMS, str(caught.exception))
        self.assertNotIn("see Builds & Logs", str(caught.exception))
        for selected in (set(), {ODD}):
            with self.subTest(selected=selected):
                self.assertEqual(applier.plan(selected, self.all_mods(), self.settings), [("sync", "layer")])
                with self.assertRaisesRegex(applier.StepFailed, TEAMS):
                    self.apply([("sync", "layer")], selected)
                self.assertEqual((self.romfs / TEAMS).read_bytes(), b"edited in a roster editor")
                self.assertEqual((self.romfs / PLAYERS).read_bytes(), ROSTER[PLAYERS])
                self.assertEqual((self.backups() / "romfs" / TEAMS).read_bytes(), GAME_FILES[TEAMS])

    def test_a_damaged_backup_is_never_restored(self):
        self.pack(ODD, ROSTER, MANIFEST)
        self.go({ODD})
        (self.backups() / "romfs" / PLAYERS).write_bytes(b"not the original")
        with self.assertRaisesRegex(applier.StepFailed, PLAYERS):
            self.go(set())
        self.assertEqual((self.romfs / PLAYERS).read_bytes(), ROSTER[PLAYERS])
        self.assertEqual((self.romfs / TEAMS).read_bytes(), ROSTER[TEAMS])

    def test_a_locked_game_file_is_a_plain_refusal_from_the_layer(self):
        self.pack(ODD, ROSTER, MANIFEST)
        with mock.patch("app.packs._put", side_effect=packs.PackError("PLAYERS.BIN is open elsewhere")):
            with self.assertRaisesRegex(applier.PackRefused, "open elsewhere") as caught:
                self.go({ODD})
        self.assertEqual(caught.exception.mod_id, "layer")
        self.assertEqual(self.journal()[-1]["status"], "failed")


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
            self.go({ODD})
        self.assertEqual(self.journal()[-1]["status"], "running")
        self.assertEqual((self.romfs / PLAYERS).read_bytes(), ROSTER[PLAYERS])   # stopped half-way
        self.assertEqual((self.romfs / TEAMS).read_bytes(), GAME_FILES[TEAMS])
        self.assertTrue((self.backups() / "layer.json").exists())
        self.assertEqual(applier.pending_from_journal(self.settings), [("sync", "layer")])
        self.assertEqual(applier.plan({ODD}, self.all_mods(), self.settings), [("sync", "layer")])
        self.go({ODD})
        self.assertEqual(applier.pending_from_journal(self.settings), [])
        self.assertTrue(applier.is_installed(self.mod(ODD), self.settings))
        for rel, data in ROSTER.items():
            self.assertEqual((self.backups() / "romfs" / rel).read_bytes(), GAME_FILES[rel])
        self.go(set())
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
            self.go({ODD})
        self.assertEqual(applier.plan(set(), self.all_mods(), self.settings), [("sync", "layer")])
        self.go(set())
        after = self.snapshot()
        after.pop("romfs_list.tsv.orig", None)
        self.assertEqual(after, before)
        self.assertFalse(self.backups().exists())

    def test_an_interrupted_uninstall_is_redone(self):
        self.pack(ODD, ROSTER, MANIFEST)
        before = self.snapshot()
        self.go({ODD})
        real, calls = packs._put, []

        def cut(src, dest, **kw):
            calls.append(dest)
            if len(calls) == 2:
                raise KeyboardInterrupt("power cut")
            real(src, dest, **kw)

        with mock.patch("app.packs._put", side_effect=cut), self.assertRaises(KeyboardInterrupt):
            self.go(set())
        self.assertEqual(applier.pending_from_journal(self.settings), [("sync", "layer")])
        self.assertEqual(applier.plan(set(), self.all_mods(), self.settings), [("sync", "layer")])
        self.go(set())
        after = self.snapshot()
        after.pop("romfs_list.tsv.orig")
        self.assertEqual(after, before)
        self.assertFalse(self.backups().exists())

    def test_an_old_pack_step_in_the_journal_is_not_a_redo(self):
        self.pack(ODD, ROSTER, MANIFEST)
        self.settings.state.mkdir(parents=True, exist_ok=True)
        (self.settings.state / "journal.json").write_text(json.dumps(
            [{"step": ["install", ODD], "status": "running", "output": ""}]), encoding="utf-8")
        self.assertEqual(applier.plan(set(), self.all_mods(), self.settings), [])
        self.go({ODD})
        self.assertEqual([e["step"] for e in self.journal()], [["sync", "layer"]])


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

    def test_state_does_not_block_play_when_two_packs_share_a_file(self):
        body = self.state()
        self.assertIsNone(body["play_block"])   # "other" is lower in the list, so it wins
        self.request("/api/select", {"id": "other", "on": False})
        self.assertIsNone(self.state()["play_block"])

    def test_status_error_names_the_changed_file(self):
        self.request("/api/select", {"id": "other", "on": False})
        self.go({ODD})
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
        self.go({ODD})
        (self.romfs / PLAYERS).write_bytes(GAME_FILES[PLAYERS])
        (self.backups() / "romfs" / PLAYERS).write_bytes(b"damaged backup!!")
        with self.assertRaisesRegex(applier.StepFailed, "backup of " + PLAYERS) as caught:
            self.go({ODD})
        self.assertIn("Nothing in the game was changed", str(caught.exception))
        self.assertEqual((self.romfs / PLAYERS).read_bytes(), GAME_FILES[PLAYERS])

    def test_a_pack_that_gained_a_file_the_game_lacks_can_still_go_off(self):
        folder = self.pack(ODD, ROSTER, MANIFEST)
        before = self.snapshot()
        self.go({ODD})
        (folder / "romfs" / "FRONTEND/STATS/NEW.BIN").write_bytes(b"v2.2 adds a file")   # v2.2 unzipped over v2.1
        with self.assertRaisesRegex(applier.StepFailed, "has no file FRONTEND/STATS/NEW.BIN"):
            applier.is_installed(self.mod(ODD), self.settings)
        with self.assertRaisesRegex(applier.StepFailed, "has no file FRONTEND/STATS/NEW.BIN"):
            applier.plan({ODD}, self.all_mods(), self.settings)
        self.assertEqual(applier.plan(set(), self.all_mods(), self.settings), [("sync", "layer")])
        self.go(set())
        self.assertEqual(self.without_orig(), before)
        self.assertFalse(self.backups().exists())

    def test_a_lost_record_never_costs_an_original(self):
        self.pack(ODD, ROSTER, MANIFEST)
        self.go({ODD})
        (self.backups() / "layer.json").unlink()
        installed = self.snapshot()
        self.assertIs(applier.is_installed(self.mod(ODD), self.settings), False)
        for selected in ({ODD}, set()):
            with self.subTest(selected=selected):
                with self.assertRaises(applier.StepFailed) as caught:
                    self.go(selected)
                self.assertIn("cannot tell which is the original", str(caught.exception))
                self.assertEqual(self.snapshot(), installed)
                for rel in ROSTER:
                    self.assertEqual((self.backups() / "romfs" / rel).read_bytes(), GAME_FILES[rel])
                self.assertEqual(self.journal()[-1]["status"], "failed")

    def test_backups_made_before_the_record_are_tidied_when_they_match(self):
        self.pack(ODD, ROSTER, MANIFEST)
        before = self.snapshot()
        with mock.patch("app.layer._write_layer", side_effect=KeyboardInterrupt("power cut")), \
                self.assertRaises(KeyboardInterrupt):
            self.go({ODD})
        self.assertTrue((self.backups() / "romfs" / PLAYERS).exists())
        self.assertFalse((self.backups() / "layer.json").exists())
        self.assertEqual(applier.plan(set(), self.all_mods(), self.settings), [("sync", "layer")])
        self.go(set())
        self.assertFalse(self.backups().exists())
        self.assertEqual(self.without_orig(), before)

    def test_an_older_version_has_its_own_status_and_play_updates_it(self):
        folder = self.pack(ODD, ROSTER, MANIFEST)
        before = self.snapshot()
        self.go({ODD})
        (folder / "romfs" / PLAYERS).write_bytes(b"rosters after the trade deadline")   # changed
        (folder / "romfs" / TEAMS).unlink()                                              # dropped
        with self.assertRaises(applier.PackNote) as caught:
            applier.is_installed(self.mod(ODD), self.settings)
        self.assertEqual(caught.exception.kind, "older")
        self.assertIn("older version", str(caught.exception))
        self.assertEqual(applier.plan({ODD}, self.all_mods(), self.settings), [("sync", "layer")])
        self.go({ODD})
        self.assertEqual((self.romfs / PLAYERS).read_bytes(), b"rosters after the trade deadline")
        self.assertEqual((self.romfs / TEAMS).read_bytes(), GAME_FILES[TEAMS])
        self.assertEqual(sorted(p.relative_to(self.backups() / "romfs").as_posix()
                                for p in (self.backups() / "romfs").rglob("*") if p.is_file()),
                         [PLAYERS])
        self.assertEqual(self.tsv_sizes()["/" + TEAMS], len(GAME_FILES[TEAMS]))
        self.assertTrue(applier.is_installed(self.mod(ODD), self.settings))
        self.go(set())
        self.assertEqual(self.without_orig(), before)

    def test_a_pack_that_gained_a_file_is_part_way_until_play_finishes_it(self):
        folder = self.pack(ODD, ROSTER, MANIFEST)
        before = self.snapshot()
        self.go({ODD})
        (folder / "romfs" / OTHER).parent.mkdir(parents=True, exist_ok=True)
        (folder / "romfs" / OTHER).write_bytes(b"gained in v2.2")   # a file the game has
        with self.assertRaises(applier.PackNote) as caught:
            applier.is_installed(self.mod(ODD), self.settings)
        self.assertEqual(caught.exception.kind, "partly")
        self.go({ODD})
        self.assertEqual((self.romfs / OTHER).read_bytes(), b"gained in v2.2")
        self.assertTrue(applier.is_installed(self.mod(ODD), self.settings))
        self.go(set())
        self.assertEqual(self.without_orig(), before)

    def test_a_partly_installed_pack_has_its_own_status(self):
        self.pack(ODD, ROSTER, MANIFEST)
        self.go({ODD})
        (self.romfs / TEAMS).write_bytes(GAME_FILES[TEAMS])   # as an uninstall stopped half-way leaves it
        with self.assertRaises(applier.PackNote) as caught:
            applier.is_installed(self.mod(ODD), self.settings)
        self.assertEqual(caught.exception.kind, "partly")

    def test_a_switched_off_pack_still_in_the_game_reads_as_installed(self):
        self.pack(ODD, ROSTER, MANIFEST)
        self.go({ODD})
        mods_now = self.all_mods()
        self.assertTrue(applier.layer_status(self.mod(ODD), self.settings, set(), mods_now))
        self.assertTrue(applier.in_game(self.mod(ODD), self.settings, mods_now))
        self.assertTrue(applier.layer_status(self.mod(ODD), self.settings, {ODD}, mods_now))
        self.go(set())
        self.assertFalse(applier.in_game(self.mod(ODD), self.settings, self.all_mods()))

    def test_a_pack_sharing_a_file_reads_on_with_the_real_selection(self):
        self.pack(ODD, ROSTER, MANIFEST)
        self.pack("other", {PLAYERS: b"other rosters"}, {"name": "Other Rosters"})
        self.go({ODD, "other"})
        mods_now = self.all_mods()
        self.assertTrue(applier.layer_status(self.mod(ODD), self.settings, {ODD, "other"}, mods_now))
        self.assertTrue(applier.in_game(self.mod(ODD), self.settings, mods_now))   # off: still in the game

    def test_the_journal_never_carries_a_step_for_a_game_file_mod(self):
        self.pack(ODD, ROSTER, MANIFEST)
        with self.assertRaisesRegex(ValueError, "layer sync"):
            self.apply([("uninstall", ODD)])

    def test_status_notes_reach_the_page(self):
        folder = self.pack(ODD, ROSTER, MANIFEST)
        self.go({ODD})
        (folder / "romfs" / PLAYERS).write_bytes(b"rosters after the trade deadline")
        app = server.App(self.settings, self.settings.state / "settings.json")
        with mock.patch("app.builder.state", return_value={}):
            row = next(m for m in app.state(refresh=True)["mods"] if m["id"] == ODD)
        self.assertEqual(row["status_note"], "older")
        self.assertIsNone(row["status_error"])
        self.assertIsNone(row["installed"])

    def test_only_backups_are_flushed_to_disk(self):
        self.pack(ODD, ROSTER, MANIFEST)
        real, puts = packs._put, []

        def put(src, dest, durable=False):
            puts.append((Path(dest), durable))
            real(src, dest, durable)

        with mock.patch("app.packs._put", side_effect=put), \
                mock.patch("app.packs.os.fsync", wraps=packs.os.fsync) as fsync:
            self.go({ODD})
        backups = [d for dest, d in puts if dest.is_relative_to(self.game / "mod-backups")]
        game = [d for dest, d in puts if dest.is_relative_to(self.romfs)]
        self.assertEqual(backups, [True] * len(ROSTER))
        self.assertEqual(game, [False] * len(ROSTER))
        # the backups and the index's original (the layer's record is replaced atomically, not flushed)
        self.assertEqual(fsync.call_count, len(ROSTER) + 1)

    def test_record_paths_outside_the_romfs_are_refused(self):
        self.pack(ODD, ROSTER, MANIFEST)
        self.go({ODD})
        record_path = self.backups() / "layer.json"
        good = record_path.read_text(encoding="utf-8")
        outside = self.game / "game" / "outside.bin"
        outside.write_bytes(b"not a romfs file")
        for bad in ("../outside.bin", str(outside), "/FRONTEND/X.BIN", "FRONTEND/../../outside.bin"):
            with self.subTest(bad=bad):
                record = json.loads(good)
                record["files"]["BAD"] = {"path": bad, "original": "0" * 64, "built": "1" * 64,
                                          "inputs": "", "from": [ODD]}
                record_path.write_text(json.dumps(record), encoding="utf-8")
                with self.assertRaisesRegex(applier.StepFailed, "damaged"):
                    applier.is_installed(self.mod(ODD), self.settings)
                with self.assertRaisesRegex(applier.StepFailed, "damaged"):
                    self.go(set())
                self.assertEqual(outside.read_bytes(), b"not a romfs file")
                self.assertEqual((self.romfs / PLAYERS).read_bytes(), ROSTER[PLAYERS])

    def test_an_index_that_is_not_text_is_a_plain_failure(self):
        self.pack(ODD, ROSTER, MANIFEST)
        self.tsv.write_bytes(b"\xff\xfe\x00garbage")
        with self.assertRaisesRegex(applier.StepFailed, "not readable text"):
            self.go({ODD})
        self.assertEqual(self.journal()[-1]["status"], "failed")
        self.assertEqual(applier.pending_from_journal(self.settings), [("sync", "layer")])

    def test_a_read_only_game_file_is_a_plain_failure_and_nothing_is_half_written(self):
        self.pack(ODD, ROSTER, MANIFEST)
        before = self.snapshot()
        target = self.romfs / TEAMS
        os.chmod(target, stat.S_IREAD)
        self.addCleanup(os.chmod, target, stat.S_IREAD | stat.S_IWRITE)
        with self.assertRaises(applier.StepFailed) as caught:
            self.go({ODD})
        text = str(caught.exception)
        self.assertIn(str(target), text)
        self.assertIn("read-only", text)
        self.assertNotIn("Traceback", text)
        self.assertEqual(target.read_bytes(), GAME_FILES[TEAMS])
        self.assertEqual(list(self.game.rglob("*.modtmp")), [])
        self.assertEqual(self.journal()[-1]["status"], "failed")
        os.chmod(target, stat.S_IREAD | stat.S_IWRITE)   # the user clears it; the next Play finishes the job
        self.go({ODD})
        self.assertTrue(applier.is_installed(self.mod(ODD), self.settings))
        self.go(set())
        self.assertEqual(self.without_orig(), before)

    def test_an_lf_only_index_stays_lf(self):
        lines = self.tsv.read_bytes().replace(b"\r\n", b"\n")
        self.tsv.write_bytes(lines)
        self.pack(ODD, ROSTER, MANIFEST)
        before = self.snapshot()
        self.go({ODD})
        self.assertNotIn(b"\r", self.tsv.read_bytes())
        self.assertEqual(self.tsv_sizes()["/" + PLAYERS], len(ROSTER[PLAYERS]))
        self.go(set())
        self.assertEqual(self.without_orig(), before)

    def test_nothing_is_hashed_while_a_pack_is_off(self):
        self.pack(ODD, ROSTER, MANIFEST)
        app = server.App(self.settings, self.settings.state / "settings.json")
        with mock.patch("app.packs._hash_file", side_effect=AssertionError("hashed")) as hashed, \
                mock.patch("app.builder.state", return_value={}):
            self.assertIs(applier.is_installed(self.mod(ODD), self.settings), False)
            self.assertEqual(applier.plan(set(), self.all_mods(), self.settings), [])
            self.assertEqual(applier.plan({ODD}, self.all_mods(), self.settings), [("sync", "layer")])
            self.assertIsNone(launcher.layer_block({ODD}, self.all_mods(), self.settings))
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
        self.go({ODD})
        (folder / "romfs" / TEAMS).unlink()   # the new version no longer replaces TEAMS
        real = layer._write_layer
        writes = []

        def crash_after_the_final_record(settings, files):   # the final record is on disk, then the power goes
            real(settings, files)
            writes.append(files)
            if len(writes) == 2:
                raise KeyboardInterrupt("power cut")

        with mock.patch("app.layer._write_layer", side_effect=crash_after_the_final_record), \
                self.assertRaises(KeyboardInterrupt):
            self.go({ODD})
        self.go({ODD})
        self.assertEqual((self.romfs / TEAMS).read_bytes(), GAME_FILES[TEAMS])
        self.assertEqual(self.tsv_sizes()["/" + TEAMS], len(GAME_FILES[TEAMS]))
        self.assertTrue(applier.is_installed(self.mod(ODD), self.settings))
        self.go(set())
        after = self.snapshot()
        after.pop("romfs_list.tsv.orig")
        self.assertEqual(after, before)

    def test_a_stray_backup_beside_a_record_names_the_file_not_the_folder(self):
        folder = self.pack(ODD, ROSTER, MANIFEST)
        self.go({ODD})
        stray = self.backups() / "romfs" / OTHER
        stray.parent.mkdir(parents=True, exist_ok=True)
        stray.write_bytes(b"stray backup")
        (folder / "romfs" / OTHER).parent.mkdir(parents=True, exist_ok=True)
        (folder / "romfs" / OTHER).write_bytes(b"gained in v2.2")
        installed = self.snapshot()
        with self.assertRaises(applier.StepFailed) as caught:
            self.go({ODD})
        text = str(caught.exception)
        self.assertIn(str(stray), text)
        self.assertNotIn(f"then delete {self.backups()}.", text)
        self.assertEqual(self.snapshot(), installed)
        self.assertTrue((self.backups() / "layer.json").exists())

    def test_an_off_pack_that_gained_a_file_the_game_lacks_is_a_takes_it_out_note(self):
        folder = self.pack(ODD, ROSTER, MANIFEST)
        self.go({ODD})
        (folder / "romfs" / "FRONTEND/STATS/NEW.BIN").write_bytes(b"v2.2 adds a file")
        with self.assertRaises(applier.PackNote) as caught:
            applier.is_installed(self.mod(ODD), self.settings)
        self.assertEqual(caught.exception.kind, "missing")
        app = server.App(self.settings, self.settings.state / "settings.json")
        with mock.patch("app.builder.state", return_value={}):
            app.select({"id": ODD, "on": False})
            row = next(m for m in app.state(refresh=True)["mods"] if m["id"] == ODD)
            self.assertIsNone(row["status_note"])   # off but still in the game: HOME says installed
            self.assertIs(row["installed"], True)
            self.assertIsNone(row["status_error"])
            app.select({"id": ODD, "on": True})
            row = next(m for m in app.state(refresh=True)["mods"] if m["id"] == ODD)
            self.assertIsNone(row["status_note"])
            self.assertIn("has no file FRONTEND/STATS/NEW.BIN", row["status_error"])


class RemoveAndUpdateTests(PackFixture):
    """Downloaded game-file mods that are off but still in the game."""

    def setUp(self):
        super().setUp()
        self.pack("clubhouse", ROSTER, dict(MANIFEST, name="Clubhouse"))
        self.before = self.snapshot()
        self.go({"clubhouse"})
        self.app = server.App(self.settings, self.settings.state / "settings.json")
        config.write_json_atomic(self.settings.state / "selection.json", [])
        config.write_json_atomic(self.settings.state / "installed.json", {"clubhouse": "2026.11.1"})
        # a stale per-mod step an older manager left behind
        config.write_json_atomic(self.settings.state / "journal.json",
                                 [{"step": ["uninstall", "clubhouse"], "status": "running", "output": ""}])

    def test_remove_takes_the_files_out_first(self):
        log = []
        with mock.patch.object(self.app.session, "add", log.append):
            self.assertEqual(self.app._remove_mod(self.settings, "clubhouse"), "Removed Clubhouse.")
        after = self.snapshot()
        after.pop("romfs_list.tsv.orig", None)
        self.assertEqual(after, self.before)
        self.assertFalse((self.settings.mods / "clubhouse").exists())
        self.assertEqual(applier.pending_from_journal(self.settings), [])
        self.assertFalse(self.backups().exists())

    def test_update_takes_the_old_files_out_before_the_download(self):
        index = {"release": "2026.11.2"}
        self.app._take_out_before_update(index, self.settings, lambda line: None)
        after = self.snapshot()
        after.pop("romfs_list.tsv.orig", None)
        self.assertEqual(after, self.before)
        self.assertEqual(applier.pending_from_journal(self.settings), [])


if __name__ == "__main__":
    unittest.main()
