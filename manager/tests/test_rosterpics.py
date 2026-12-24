"""app/rosterpics.py and app/picworker.py: faces, college logos and uniforms on the ROSTERS screen. Packs are made
in the test (tests/test_tex_tx12.py's make_pack); no game data."""
import importlib.util
import json
import subprocess
import sys
from pathlib import Path

from app import rostereditor as ed, rosterpics as pics
from tests.fixtures import PackFixture
from tests.test_tex_tx12 import make_pack, mip_size, rand, spec, stored

import unittest
import unittest.mock

HAVE_NUMPY = importlib.util.find_spec("numpy") is not None
RGBA8 = 0x02
ROOT = Path(__file__).resolve().parents[1]
FACE = "NSW/CHARACTERS/HEADS/RUTH_BABE/RUTH_BABE-COLOR.TEX"
PNG = (b"\x89PNG\r\n\x1a\n" + b"\x00\x00\x00\rIHDR" + (8).to_bytes(4, "big") + (4).to_bytes(4, "big")
       + bytes([8, 6, 0, 0, 0]) + b"\x00" * 4)


def small_pack(path: Path, *names):
    specs = [spec(n, RGBA8, 8, 4, 1, [(0, 1, stored(rand(k, mip_size(RGBA8, 8, 4))))])
             for k, n in enumerate(names)]
    path.parent.mkdir(parents=True, exist_ok=True)
    make_pack(path, specs)


class Pictures(PackFixture):
    def setUp(self):
        super().setUp()
        lines = []
        for rel, names in ((FACE, ["ruth_babe-color"]),
                           ("NSW/CHARACTERS/HEADS/RUTH_BABEL/RUTH_BABEL-COLOR.TEX", ["ruth_babel-color"]),
                           ("NSW/UI/ART/TEXTURES/LOGO1.TEX", ["logo1uni_tech", "logo1_spi"]),
                           ("NSW/UI/ART/TEXTURES/LOGO2.TEX", ["logo2_spi"]),
                           ("NSW/UNIFORMS/NCAA/TECH/HOME/UNIFORM.TEX", ["jersey-color"]),
                           ("NSW/UNIFORMS/NCAA/TECH/AWAY/UNIFORM.TEX", ["jersey-color"])):
            small_pack(self.romfs / rel, *names)
            lines.append(f"{(self.romfs / rel).stat().st_size}\t0\t/{rel}")
        with self.tsv.open("ab") as f:
            f.write(("\r\n".join(lines) + "\r\n").encode())
        self.mine = self.settings.mods / "Mine"
        self.mine.mkdir()
        (self.mine / "mod.json").write_text('{"name": "Mine"}', encoding="utf-8")
        self.target = ed.Target(self.mod("Mine"), True, self.settings)

    def test_face_folder_by_prefix(self):
        self.assertEqual(pics.face_folders(self.settings, "Babe", "Ruth"), ["RUTH_BABE", "RUTH_BABEL"])
        self.assertEqual(pics.face_folders(self.settings, "Lou", "Gehrig"), [])
        self.assertEqual(pics.face_pack("RUTH_BABE"), (FACE, "ruth_babe-color"))

    def test_names_in(self):
        rows = pics.names_in(self.settings, "nsw/ui/art/textures/logo1.tex")
        self.assertEqual([(r["name"], r["width"], r["can_change"]) for r in rows],
                         [("logo1uni_tech", 8, True), ("logo1_spi", 8, True)])
        for bad in ("../x.TEX", "NSW/X.BIN", "NSW/NOPE.TEX"):
            with self.assertRaises(pics.PictureError):
                pics.names_in(self.settings, bad)

    def test_colleges_from_uniform_list(self):
        class T:
            def __init__(self, short):
                self.short, self.full, self.city, self.name = short, "Tech Owls", "Tech", "Owls"
        teams = [T("SPI"), T("TECH")]
        data = json.dumps({"uniforms": [
            {"gameid": 1, "assetname": "home", "uniform_path": "NCAA/TECH"},
            {"gameid": 1, "assetname": "away", "uniform_path": "NCAA/TECH"},
            {"gameid": 0, "assetname": "home", "uniform_path": "AL/SPI"}]}).encode()
        out = pics.colleges(self.settings, data, teams)
        self.assertEqual(len(out), 1)
        self.assertEqual(out[0]["t"], 1)
        self.assertEqual(out[0]["logos"], [["NSW/UI/ART/TEXTURES/LOGO1.TEX", "logo1uni_tech"]])
        self.assertEqual(out[0]["uniforms"], ["NSW/UNIFORMS/NCAA/TECH/HOME/UNIFORM.TEX",
                                              "NSW/UNIFORMS/NCAA/TECH/AWAY/UNIFORM.TEX"])
        with self.assertRaises(pics.PictureError):
            pics.colleges(self.settings, b"nope", teams)

    def test_replace_writes_textures_part(self):
        before = self.snapshot()
        path = pics.replace(self.settings, self.target, FACE.lower(), "RUTH_BABE-color", PNG)
        self.assertEqual(path, self.mine / "textures" / FACE / "ruth_babe-color.png")
        self.assertEqual(path.read_bytes(), PNG)
        self.assertEqual(self.snapshot(), before)                     # the game is untouched
        mod = self.mod("Mine")
        from app import layer
        self.assertEqual([(rel, p.detail) for rel, p in layer.texture_parts(mod)], [(FACE, "ruth_babe-color")])
        # a second picture for the same texture takes the first one's place
        (path.parent / "ruth_babe-color__old.png").write_bytes(PNG)
        pics.replace(self.settings, self.target, FACE, "ruth_babe-color", PNG)
        self.assertEqual([p.name for p in path.parent.iterdir()], ["ruth_babe-color.png"])
        self.assertTrue(pics.forget(self.mine, FACE, "ruth_babe-color"))
        self.assertFalse((self.mine / "textures").exists())
        self.assertFalse(pics.forget(self.mine, FACE, "ruth_babe-color"))

    def test_replace_refuses_non_png_and_unknown_name(self):
        for rel, name, data in ((FACE, "ruth_babe-color", b"GIF89a" + b"\0" * 40), (FACE, "nobody", PNG),
                                (FACE, "ruth_babe-color", b"\0" * (pics.MAX_PICTURE + 1))):
            with self.assertRaises(pics.PictureError):
                pics.replace(self.settings, self.target, rel, name, data)
        self.assertFalse((self.mine / "textures").exists())
        # My Rosters, not made yet, is made only once the picture is good
        mine = ed.target_of(self.settings, self.all_mods(), ed.MY_ROSTERS)
        with self.assertRaises(pics.PictureError):
            pics.replace(self.settings, mine, FACE, "nobody", PNG)
        self.assertFalse((self.settings.mods / ed.MY_ROSTERS).exists())
        pics.replace(self.settings, mine, FACE, "ruth_babe-color", PNG)
        self.assertTrue((self.settings.mods / ed.MY_ROSTERS / "textures" / FACE / "ruth_babe-color.png").is_file())

    def test_shown_prefers_later_mod(self):
        a = self.pack("A", {FACE.lower() + "/RUTH_BABE-COLOR.png": PNG}, sub="textures")
        b = self.pack("B", {FACE + "/ruth_babe-color__v2.png": PNG}, sub="textures")
        in_order = [self.mod("A"), self.mod("B")]
        name, path = pics.shown(in_order, FACE, "ruth_babe-color")
        self.assertEqual((name, path.parent.parent.parent.parent.parent.parent.parent), ("B", b))
        self.assertEqual(pics.shown(in_order[:1], FACE, "ruth_babe-color")[0], "A")
        self.assertIsNone(pics.shown(in_order, FACE, "other"))
        self.assertTrue(a.is_dir())

    def test_export_uses_cache_and_worker_answer(self):
        calls = []

        def fake(settings, job):
            calls.append(json.loads(job.read_text(encoding="utf-8")))
            Path(calls[-1]["out"]).write_bytes(PNG)
            return {"ok": True}
        out = pics.export(self.settings, FACE, "ruth_babe-color", run=fake)
        self.assertEqual(out.read_bytes(), PNG)
        self.assertEqual(pics.export(self.settings, FACE, "ruth_babe-color", run=fake), out)
        self.assertEqual(len(calls), 1)
        with unittest.mock.patch.object(pics, "VERSION", "next"):    # a manager that draws better draws it again
            self.assertNotEqual(pics.export(self.settings, FACE, "ruth_babe-color", run=fake), out)
        self.assertEqual(len(calls), 2)
        with self.assertRaises(pics.PictureError):
            pics.export(self.settings, "NSW/UI/ART/TEXTURES/LOGO2.TEX", "logo2_spi",
                        run=lambda s, j: {"ok": False, "error": "It broke."})

    @unittest.skipUnless(HAVE_NUMPY, "needs numpy")
    def test_worker_exports_png(self):
        out = self.settings.state / "face.png"
        out.parent.mkdir(parents=True, exist_ok=True)
        job = self.settings.state / "job.json"
        job.write_text(json.dumps({"pack": str(self.romfs / FACE), "name": "RUTH_BABE-color", "out": str(out)}),
                       encoding="utf-8")
        from app import procs
        done = subprocess.run([sys.executable, "-I", "-X", "utf8", "-c", procs.BOOT, str(ROOT / "app" / "picworker.py"),
                               str(job)], capture_output=True, text=True, timeout=120)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertEqual(json.loads(done.stdout.strip().splitlines()[-1]), {"ok": True, "width": 8, "height": 4})
        from app.tex import png
        w, h, data = png.read(out)
        self.assertEqual((w, h, len(data)), (8, 4, 128))
        job.write_text(json.dumps({"pack": str(self.romfs / FACE), "name": "nobody", "out": str(out)}), encoding="utf-8")
        done = subprocess.run([sys.executable, "-I", "-X", "utf8", "-c", procs.BOOT, str(ROOT / "app" / "picworker.py"),
                               str(job)], capture_output=True, text=True, timeout=120)
        self.assertEqual(done.returncode, 1)
        self.assertFalse(json.loads(done.stdout.strip().splitlines()[-1])["ok"])


if __name__ == "__main__":
    unittest.main()
