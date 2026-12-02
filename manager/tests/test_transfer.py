import json
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

from app import config, mods, transfer


def make_zip(path: Path, members: dict) -> Path:
    with zipfile.ZipFile(path, "w") as zf:
        for name, data in members.items():
            zf.writestr(name, data)
    return path


def manifest(name="Cool", **extra) -> bytes:
    return json.dumps({"name": name, **extra}).encode()


class TransferCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.settings = config.Settings(mods=self.tmp / "mods", state=self.tmp / "state")
        self.settings.mods.mkdir()
        self.settings.state.mkdir()

    def zip(self, members, name="cool.zip"):
        return make_zip(self.tmp / name, members)


class ImportTests(TransferCase):
    def test_import_flat_zip(self):
        z = self.zip({"mod.json": manifest(), "data/a.txt": "a"}, "My Mod.zip")
        self.assertEqual(transfer.import_zip(z, self.settings), "My Mod")
        self.assertEqual((self.settings.mods / "My Mod" / "data" / "a.txt").read_text(), "a")

    def test_import_single_top_folder(self):
        z = self.zip({"Inner/mod.json": manifest(), "Inner/x.txt": "x"}, "other.zip")
        self.assertEqual(transfer.import_zip(z, self.settings), "Inner")
        self.assertTrue((self.settings.mods / "Inner" / "x.txt").is_file())

    def test_import_name_taken_gets_number(self):
        z = self.zip({"Inner/mod.json": manifest()})
        self.assertEqual(transfer.import_zip(z, self.settings), "Inner")
        self.assertEqual(transfer.import_zip(z, self.settings), "Inner (2)")
        self.assertEqual(transfer.import_zip(z, self.settings), "Inner (3)")

    def test_import_drops_macos_junk(self):
        z = self.zip({"mod.json": manifest(), "__MACOSX/._mod.json": "j", "Thumbs.db": "j",
                      "sub/desktop.ini": "j", "sub/.DS_Store": "j", "sub/keep.txt": "k"})
        mod_id = transfer.import_zip(z, self.settings)
        names = sorted(p.name for p in (self.settings.mods / mod_id).rglob("*"))
        self.assertEqual(names, ["keep.txt", "mod.json", "sub"])

    def test_import_refuses_zip_slip(self):
        z = self.zip({"mod.json": manifest(), "../evil.txt": "x"})
        with self.assertRaises(transfer.TransferError) as caught:
            transfer.import_zip(z, self.settings)
        self.assertIn("../evil.txt", str(caught.exception))
        self.assertEqual(list(self.settings.mods.iterdir()), [])
        self.assertFalse((self.tmp / "evil.txt").exists())

    def test_import_refuses_program(self):
        z = self.zip({"mod.json": manifest(), "run.EXE": "x"})
        with self.assertRaises(transfer.TransferError) as caught:
            transfer.import_zip(z, self.settings)
        self.assertIn("run.EXE", str(caught.exception))
        self.assertEqual(list(self.settings.mods.iterdir()), [])

    def test_import_refuses_without_mod_json(self):
        z = self.zip({"a/x.txt": "x", "b/y.txt": "y"})
        with self.assertRaises(transfer.TransferError) as caught:
            transfer.import_zip(z, self.settings)
        self.assertEqual(str(caught.exception), "This zip has no mod.json, so it is not a mod.")

    def test_import_bad_manifest_message(self):
        z = self.zip({"mod.json": b"{ nope"})
        with self.assertRaises(transfer.TransferError) as caught:
            transfer.import_zip(z, self.settings)
        self.assertIn("cannot read", str(caught.exception))
        self.assertEqual(list(self.settings.mods.iterdir()), [])

    def test_import_refuses_too_many_files(self):
        z = self.zip({"mod.json": manifest(), "a.txt": "a", "b.txt": "b"})
        with mock.patch.object(transfer, "MAX_FILES", 2):
            with self.assertRaises(transfer.TransferError):
                transfer.import_zip(z, self.settings)

    def test_import_refuses_too_big(self):
        z = self.zip({"mod.json": manifest(), "a.txt": "abcdef"})
        with mock.patch.object(transfer, "MAX_BYTES", 10):
            with self.assertRaises(transfer.TransferError):
                transfer.import_zip(z, self.settings)

    def _refuses_programs(self, key, value):
        z = self.zip({"mod.json": manifest(**{key: value}), "a.txt": "a"})
        with self.assertRaises(transfer.TransferError) as caught:
            transfer.import_zip(z, self.settings)
        self.assertEqual(str(caught.exception), "This mod runs programs, so it can't be added "
                         "from a zip; mods from a zip may only change game files and the game's code.")
        self.assertEqual(list(self.settings.mods.iterdir()), [])

    def test_import_refuses_files_steps(self):
        self._refuses_programs("files", {"install": ["cmd", "/c", "x"]})

    def test_import_refuses_server(self):
        self._refuses_programs("server", {"cmd": ["x"]})

    def test_import_refuses_runtime(self):
        self._refuses_programs("runtime", {"part": "x"})

    def test_zip_with_code_imports_and_marks(self):
        from app import codemods
        z = self.zip({"mod.json": manifest(patches="p.txt", author="Sam"), "p.txt": "set a MLB_A 1\n",
                      "code/b.patch": "set b MLB_B 1\n"})
        mod_id = transfer.import_zip(z, self.settings)
        self.assertIn(mod_id, codemods.load_state(self.settings)["imported"])
        sets = {c.name: c for c in codemods.plan(self.settings, mods.load_all(self.settings))}
        self.assertEqual(sets["a"].foreign, "Made by Sam. This changes the game's code.")
        self.assertFalse(codemods.is_on(sets["a"], True, codemods.load_state(self.settings)))
        self.assertFalse(codemods.is_on(sets["b"], True, codemods.load_state(self.settings)))

    def test_label_recorded_before_the_folder_moves_in(self):
        from app import codemods
        z = self.zip({"mod.json": manifest(patches="p.txt"), "p.txt": "set a MLB_A 1\n"})
        with mock.patch("app.codemods.mark_imported", side_effect=OSError("disk full")):
            with self.assertRaises(transfer.TransferError):
                transfer.import_zip(z, self.settings)
        self.assertEqual([p.name for p in self.settings.mods.iterdir()], [])
        with mock.patch("app.transfer.os.rename", side_effect=OSError("busy")):
            with self.assertRaises(transfer.TransferError):
                transfer.import_zip(z, self.settings)
        self.assertEqual(codemods.load_state(self.settings)["imported"], [])

    def test_zip_without_code_is_not_marked(self):
        from app import codemods
        transfer.import_zip(self.zip({"mod.json": manifest(), "romfs/CROSS/X.BIN": "x"}), self.settings)
        self.assertEqual(codemods.load_state(self.settings)["imported"], [])

    def test_patches_file_outside_the_mod_refused(self):
        z = self.zip({"mod.json": manifest(patches="../../outside.txt"), "p.txt": "set a MLB_A 1\n"})
        (self.settings.mods.parent / "outside.txt").write_text("set a MLB_A 1\n", encoding="utf-8")
        with self.assertRaises(transfer.TransferError):
            transfer.import_zip(z, self.settings)
        self.assertEqual([p.name for p in self.settings.mods.iterdir()], [])

    def test_programs_still_refused(self):
        for key in ("files", "server", "runtime"):
            with self.subTest(key=key):
                self.assertIn("runs programs", transfer.unsafe_manifest({"name": "x", key: {}}))
        self.assertIsNone(transfer.unsafe_manifest({"name": "x", "patches": "p.txt"}))

    def test_import_never_switches_on(self):
        config.write_json_atomic(self.settings.state / "selection.json", ["other"])
        mod_id = transfer.import_zip(self.zip({"mod.json": manifest()}), self.settings)
        ids = json.loads((self.settings.state / "selection.json").read_text())
        self.assertEqual(ids, ["other"])
        self.assertNotIn(mod_id, ids)


class ExportTests(TransferCase):
    def test_export_round_trip(self):
        folder = self.settings.mods / "Cool"
        (folder / "data").mkdir(parents=True)
        (folder / "mod.json").write_bytes(manifest())
        (folder / "data" / "a.txt").write_text("a")
        mod = mods.load_all(self.settings)[0]
        out = transfer.export_zip(mod, self.settings)
        self.assertEqual(out, self.settings.state / "exports" / "Cool.zip")
        with zipfile.ZipFile(out) as zf:
            self.assertEqual(sorted(zf.namelist()), ["Cool/data/a.txt", "Cool/mod.json"])
        self.assertEqual(transfer.import_zip(out, self.settings), "Cool (2)")

    def test_export_release_mod_ships_only_listed(self):
        folder = self.settings.mods / "Rel"
        folder.mkdir()
        (folder / "mod.json").write_bytes(manifest("Rel", ship=["keep/*.txt"]))
        (folder / "keep").mkdir()
        (folder / "keep" / "a.txt").write_text("a")
        (folder / "secret.txt").write_text("s")
        mod = mods.load_all(self.settings)[0]
        out = transfer.export_zip(mod, self.settings)
        with zipfile.ZipFile(out) as zf:
            self.assertEqual(sorted(zf.namelist()), ["Rel/keep/a.txt", "Rel/mod.json"])


class RemoveTests(TransferCase):
    def make(self, mod_id="Cool"):
        folder = self.settings.mods / mod_id
        folder.mkdir()
        (folder / "mod.json").write_bytes(manifest())

    def select(self, ids):
        config.write_json_atomic(self.settings.state / "selection.json", ids)

    def test_remove_refuses_while_on(self):
        self.make()
        self.select(["Cool"])
        with mock.patch.object(transfer, "to_recycle_bin") as bin_:
            with self.assertRaises(transfer.TransferError) as caught:
                transfer.remove_mod("Cool", self.settings)
        self.assertEqual(str(caught.exception),
                         "Cool is switched on; turn it off first, then remove it.")
        bin_.assert_not_called()

    def test_remove_refuses_while_in_game(self):
        self.make()
        self.select([])
        with mock.patch.object(transfer.applier, "in_game", return_value=True), \
                mock.patch.object(transfer, "to_recycle_bin") as bin_:
            with self.assertRaises(transfer.TransferError) as caught:
                transfer.remove_mod("Cool", self.settings)
        self.assertIn("files are still in the game", str(caught.exception))
        bin_.assert_not_called()

    def test_remove_sends_folder_to_bin(self):
        self.make()
        self.select([])
        with mock.patch.object(transfer.applier, "in_game", return_value=False), \
                mock.patch.object(transfer, "to_recycle_bin") as bin_:
            transfer.remove_mod("Cool", self.settings)
        bin_.assert_called_once_with(self.settings.mods / "Cool")

    def test_removing_a_mod_forgets_its_label(self):
        from app import codemods
        self.make()
        self.select([])
        codemods.mark_imported(self.settings, "Cool")
        with mock.patch.object(transfer.applier, "in_game", return_value=False),                 mock.patch.object(transfer, "to_recycle_bin"):
            transfer.remove_mod("Cool", self.settings)
        self.assertEqual(codemods.load_state(self.settings)["imported"], [])

    def test_recycle_bin_called(self):
        target = self.tmp / "gone"
        target.mkdir()
        windll = mock.Mock()
        windll.shell32.SHFileOperationW.return_value = 0
        with mock.patch.object(transfer.ctypes, "windll", windll, create=True):
            transfer.to_recycle_bin(target)
        self.assertEqual(windll.shell32.SHFileOperationW.call_count, 1)
        windll.shell32.SHFileOperationW.return_value = 5
        with mock.patch.object(transfer.ctypes, "windll", windll, create=True):
            with self.assertRaises(transfer.TransferError):
                transfer.to_recycle_bin(target)


if __name__ == "__main__":
    unittest.main()
