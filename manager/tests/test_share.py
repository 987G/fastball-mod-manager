"""SHARE: the share zip (app/share.py) and POST /api/mods/share."""
import json
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

from app import config, mods, share, transfer


class ShareCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.settings = config.Settings(mods=self.tmp / "manager" / "mods", state=self.tmp / "manager" / "state")
        self.settings.mods.mkdir(parents=True)
        self.settings.state.mkdir()

    def make(self, folder: str, contents: dict, **manifest) -> mods.Mod:
        root = self.settings.mods / folder
        root.mkdir()
        (root / "mod.json").write_text(json.dumps({"name": folder, **manifest}), encoding="utf-8")
        for rel, data in contents.items():
            path = root / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            (path.write_bytes if isinstance(data, bytes) else path.write_text)(data)
        return next(m for m in mods.load_all(self.settings) if m.id == folder)

    def names(self, path) -> list[str]:
        with zipfile.ZipFile(path) as zf:
            return sorted(zf.namelist())


class PackTests(ShareCase):
    def test_share_leaves_out_romfs_and_programs(self):
        mod = self.make("Pack", {
            "textures/NSW/UI/A.TEX/logo.png": b"\x89PNG", "textures/notes.txt": "x",
            "rosters/teams.json": "{}", "rosters/deep/x.json": "{}", "layouts/bug.json": "[]",
            "code/a.patch": "set A 0 x\n", "code/b.txt": "x", "romfs/GAME/A.BIN": b"bin",
            "tools/run.py": "print()", "README.md": "hi", "LICENSE": "MIT", "preview.png": b"\x89PNG",
            "patches.txt": "set B 0 y\n"},
            author="Maker", version="2", description="d", art="ART_X")
        result = share.pack(mod, self.settings)
        path = Path(result["path"])
        self.assertEqual(path, self.tmp / "manager" / "Shared mods" / "Pack.zip")
        self.assertEqual(self.names(path), [
            "Pack/LICENSE", "Pack/README.md", "Pack/code/a.patch", "Pack/layouts/bug.json", "Pack/mod.json",
            "Pack/preview.png", "Pack/rosters/teams.json", "Pack/textures/NSW/UI/A.TEX/logo.png"])
        left = {g["path"]: g["files"] for g in result["left_out"]}
        self.assertEqual(left, {"code/": 1, "patches.txt": 1, "romfs/": 1, "rosters/": 1, "textures/": 1, "tools/": 1})
        self.assertEqual(sorted(result["settings_left_out"]), ["art"])
        with zipfile.ZipFile(path) as zf:
            manifest = json.loads(zf.read("Pack/mod.json"))
        self.assertEqual(manifest, {"name": "Pack", "author": "Maker", "version": "2", "description": "d"})

    def test_share_zip_imports_cleanly(self):
        mod = self.make("Bug", {"layouts/bug.json": "[]", "code/a.patch": "set A 0 x\n"}, author="M")
        path = Path(share.pack(mod, self.settings)["path"])
        other = config.Settings(mods=self.tmp / "other" / "mods", state=self.tmp / "other" / "state")
        self.assertEqual(transfer.import_zip(path, other), "Bug")
        self.assertTrue((other.mods / "Bug" / "layouts" / "bug.json").is_file())

    def test_own_folder_names_go_in_under_the_standard_ones(self):
        mod = self.make("Tex", {"pics/NSW/A.TEX/x.png": b"\x89PNG"}, textures="pics")
        names = self.names(share.pack(mod, self.settings)["path"])
        self.assertIn("Tex/textures/NSW/A.TEX/x.png", names)

    def test_share_refuses_program_mod(self):
        mod = self.make("Runs", {"layouts/a.json": "[]"},
                        files={"cwd": "{mod}", "install": ["x"], "uninstall": ["x"], "status": ["x"],
                               "installed_when": "yes"})
        with self.assertRaises(share.ShareError) as caught:
            share.pack(mod, self.settings)
        self.assertIn("runs programs", str(caught.exception))
        self.assertFalse(share.out_dir(self.settings).exists())

    def test_share_refuses_empty(self):
        mod = self.make("Empty", {"romfs/A.BIN": b"x", "README.md": "hi"})
        with self.assertRaises(share.ShareError) as caught:
            share.pack(mod, self.settings)
        self.assertIn("nothing", str(caught.exception))

    def test_share_refuses_too_big(self):
        mod = self.make("Big", {"layouts/a.json": "[" + " " * 200 + "]"})
        with mock.patch.object(share, "MAX_BYTES", 100):
            with self.assertRaises(share.ShareError):
                share.pack(mod, self.settings)

    def test_again_replaces_the_old_zip(self):
        mod = self.make("Again", {"layouts/a.json": "[]"})
        first = share.pack(mod, self.settings)["path"]
        (Path(mod.folder) / "layouts" / "b.json").write_text("[]")
        second = share.pack(mod, self.settings)["path"]
        self.assertEqual(first, second)
        self.assertIn("Again/layouts/b.json", self.names(second))
        self.assertEqual(sorted(p.name for p in share.out_dir(self.settings).iterdir()), ["Again.zip"])

    @unittest.skipUnless(hasattr(__import__("_winapi"), "CreateJunction"), "junctions are Windows only")
    def test_a_junction_under_textures_is_not_followed(self):
        import _winapi
        outside = self.tmp / "outside"
        (outside / "deep").mkdir(parents=True)
        (outside / "deep" / "secret.png").write_bytes(b"\x89PNG")
        mod = self.make("Linked", {"textures/NSW/A.TEX/x.png": b"\x89PNG"})
        _winapi.CreateJunction(str(outside), str(Path(mod.folder) / "textures" / "elsewhere"))
        result = share.pack(mod, self.settings)
        names = self.names(result["path"])
        self.assertEqual([n for n in names if "secret" in n], [])
        self.assertIn("Linked/textures/NSW/A.TEX/x.png", names)
        self.assertTrue((outside / "deep" / "secret.png").is_file())

    def test_form_url(self):
        self.assertEqual(share.form_url(),
                         "https://github.com/987G/fastball-mod-manager/issues/new?template=share-a-mod.yml")


class ShareEndpointTests(ShareCase):
    def test_share_endpoint_opens_folder_and_form(self):
        from app import server
        self.make("Bug", {"layouts/bug.json": "[]"})
        app = server.App(self.settings, self.settings.state / "settings.json")
        with mock.patch("os.startfile") as start:
            out = app.share_mod({"id": "Bug"})
        self.assertTrue(Path(out["path"]).is_file())
        self.assertEqual(out["form"], share.form_url())
        opened = [c.args[0] for c in start.call_args_list]
        self.assertEqual(opened, [str(share.out_dir(self.settings)), share.form_url()])

    def test_refusal_opens_nothing(self):
        from app import server
        self.make("Empty", {"romfs/A.BIN": b"x"})
        app = server.App(self.settings, self.settings.state / "settings.json")
        with mock.patch("os.startfile") as start:
            with self.assertRaises(server.BadRequest):
                app.share_mod({"id": "Empty"})
        start.assert_not_called()


if __name__ == "__main__":
    unittest.main()
