"""TEXTURES screen (app/textures.py): the catalog per kind, a pack's table for the grid, pictures drawn by the worker
in the background and cached, exports, replacing a texture with a PNG in a mod and putting the original back.
Synthetic packs (tests/test_tex_tx12.py's make_pack) in a synthetic game; the worker runs for real (needs numpy)."""
import dataclasses
import importlib.util
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from app import config, gamefiles, textures
from app.tex import png
from tests.test_gamefiles import make_game
from tests.test_tex_tx12 import chain, make_pack, rand, spec, stored

HAVE_NUMPY = importlib.util.find_spec("numpy") is not None
needs_numpy = unittest.skipUnless(HAVE_NUMPY, "the texture worker needs numpy")
BC1, BC3, RGBA8, ASTC = 0x0D, 0x07, 0x02, 0x59

UNIFORM = "NSW/UNIFORMS/AL/NYY/HOME/UNIFORM.TEX"
PANTS = "NSW/UNIFORMS/AL/NYY/HOME/PANTS.TEX"
CAP = "NSW/UNIFORMS/NL/LAD/AWAY/CAPHELMET.TEX"
TEAMCAP = "NSW/UNIFORMS/AL/NYY/CAPHELMET.TEX"
BATS = "NSW/OBJECTS/BATSKINS.TEX"
WEIGHT = "NSW/OBJECTS/BATWEIGHTS/BATWEIGHT_ARI.TEX"
SIGNS = "NSW/STADIUMS/NYY/TEXTURES_COLOR.TEX"
PROP = "NSW/STADIUMS/NYY/PROPS/BAR_STOOL.TEX"
LOADING = "NSW/UI/STATS/DYNAMICLOADINGSCREENS.TEX"
SHOT = "NSW/UI/ART/ACTIONSHOTS/A_1.TEX"


def entry(name, fmt, w, h, mips, seed):
    data = rand(seed, sum(chain(fmt, w, h, mips)))
    return spec(name, fmt, w, h, mips, [(0, mips, stored(data))], data=data)


def pack_bytes(specs):
    with tempfile.TemporaryDirectory() as tmp:
        return make_pack(Path(tmp) / "x.TEX", specs)


UNIFORM_SPECS = [entry("jersey-color", BC3, 16, 8, 2, 1), entry("jersey-normal", BC3, 16, 8, 2, 2),
                 entry("sleeves-color", BC1, 8, 8, 1, 3), entry("Jersey-Color", BC3, 16, 8, 2, 4),
                 entry("colorpalette", RGBA8, 4, 1, 1, 5), entry("face_roughness", BC1, 4, 4, 1, 6),
                 entry("mask", ASTC, 12, 12, 1, 7)]


class TexturesTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        files = {UNIFORM: pack_bytes(UNIFORM_SPECS), PANTS: pack_bytes([entry("pants-color", BC1, 8, 8, 1, 9)]),
                 CAP: b"x", TEAMCAP: b"x", BATS: b"x", WEIGHT: b"x", SIGNS: b"x", PROP: b"x", LOADING: b"x",
                 SHOT: b"x", "NSW/UI/GAME/THEME1.NSW": b"x", "NSW/LOADINGSCREENBACKGROUNDS/LOADINGSCREENS.TEX": b"x",
                 "NSW/LIGHTING/SKY_SCATTERING.TEX": b"x", "NSW/LIGHTING/CLOUDSCOVERAGE.TEX": b"x",
                 "NSW/LIGHTING/EXPOSUREWEIGHTING.TEX": b"x"}
        self.game = make_game(self.root, files)
        self.settings = dataclasses.replace(config.Settings(), game=self.game, mods=self.root / "mods",
                                            state=self.root / "state")
        self.mine = self.root / "mods" / "My Uniforms" / "textures"
        gamefiles.forget()
        self.exports = self.root / "exports"
        p = mock.patch.object(textures, "exports_root", return_value=self.exports)
        p.start()
        self.addCleanup(p.stop)

    def png(self, w, h, colour=(255, 0, 0, 255)):
        path = self.root / f"in{w}x{h}.png"
        png.write(path, w, h, bytes(colour) * (w * h))
        return path

    # catalog --------------------------------------------------------------------------------------------------
    def test_catalog_uniforms_by_league_team_slot(self):
        cat = textures.catalog(self.settings, "uniforms")
        self.assertEqual([g["name"] for g in cat["groups"]], ["AL", "NL"])
        nyy = cat["groups"][0]["teams"][0]
        self.assertEqual(nyy["name"], "NYY")
        self.assertEqual([s["name"] for s in nyy["slots"]], ["(team)", "HOME"])
        home = nyy["slots"][1]
        self.assertEqual([p["path"] for p in home["packs"]], [PANTS, UNIFORM])
        self.assertEqual(home["packs"][1]["label"], "Jersey and undershirt")

    def test_catalog_stadiums_and_menus_and_bats(self):
        parks = textures.catalog(self.settings, "stadiums")["groups"]
        self.assertEqual(parks[0]["name"], "NYY")
        self.assertEqual([(p["path"], p["label"]) for p in parks[0]["packs"]],
                         [(SIGNS, "Signs and surfaces"), (PROP, "PROPS / BAR_STOOL")])
        menus = textures.catalog(self.settings, "menus")["groups"]
        self.assertEqual([g["name"] for g in menus], ["ART/ACTIONSHOTS", "LOADING SCREENS", "SKY", "STATS"])
        self.assertEqual(menus[1]["packs"][0]["label"], "Loading screens")
        self.assertEqual([p["name"] for p in menus[2]["packs"]], ["CLOUDSCOVERAGE.TEX", "SKY_SCATTERING.TEX"])
        self.assertEqual(menus[3]["packs"][0]["label"], "Loading screens")
        for rel in ("NSW/LOADINGSCREENBACKGROUNDS/LOADINGSCREENS.TEX", "NSW/LIGHTING/SKY_SCATTERING.TEX"):
            self.assertEqual(textures.kind_of_pack(rel), "menus")
        self.assertEqual(textures.kind_of_pack("NSW/LIGHTING/EXPOSUREWEIGHTING.TEX"), "files")
        bats = textures.catalog(self.settings, "bats")["groups"]
        self.assertEqual([[p["path"] for p in g["packs"]] for g in bats], [[BATS], [WEIGHT]])
        with self.assertRaises(textures.TextureError):
            textures.catalog(self.settings, "sounds")

    # the pack's table -------------------------------------------------------------------------------------------
    def test_pack_marks_surface_maps_and_formats(self):
        got = textures.pack(self.settings, UNIFORM.lower(), None)
        self.assertEqual(got["path"], UNIFORM)
        self.assertTrue(got["uniform"])
        rows = {(e["index"]): e for e in got["entries"]}
        self.assertEqual(rows[0]["name"], "jersey-color")
        self.assertEqual((rows[0]["width"], rows[0]["height"], rows[0]["format"]), (16, 8, "BC3"))
        self.assertFalse(rows[0]["surface"])
        self.assertTrue(rows[1]["surface"])
        self.assertTrue(rows[5]["surface"])
        self.assertEqual((rows[6]["writable"], rows[6]["drawable"]), (False, True))   # ASTC: shown, not written
        with self.assertRaises(textures.TextureError):
            textures.pack(self.settings, "NSW/UI/GAME/THEME1.NSW", None)

    # replace / put back ----------------------------------------------------------------------------------------
    def test_replace_writes_png_in_mod_textures(self):
        (self.mine / UNIFORM).mkdir(parents=True)
        old = self.mine / UNIFORM / "JERSEY-COLOR__old.png"
        old.write_bytes(b"older picture")
        got = textures.replace(self.settings, self.mine, UNIFORM, "Jersey-Color", self.png(32, 16))
        self.assertEqual(got["note"], "2x larger")
        self.assertEqual(got["saved"], f"textures/{UNIFORM}/JERSEY-COLOR__old.png")   # the one that goes in
        self.assertEqual(old.read_bytes(), self.png(32, 16).read_bytes())
        (self.mine / UNIFORM / "JERSEY-COLOR.png").write_bytes(b"first")   # sorts before "JERSEY-COLOR__old.png"
        textures.replace(self.settings, self.mine, UNIFORM, "jersey-color", self.png(16, 8))
        self.assertEqual((self.mine / UNIFORM / "JERSEY-COLOR.png").read_bytes(), b"first")
        self.assertTrue(old.exists())           # a modder's own picture is never deleted
        self.assertEqual(textures.pack(self.settings, UNIFORM, self.mine)["entries"][0]["in_mod"], True)
        self.assertEqual(textures.mine(self.mine, UNIFORM, "jersey-color"), old)
        self.assertEqual(textures.replace(self.settings, self.mine, UNIFORM, "colorpalette",
                                          self.png(4, 1))["saved"], f"textures/{UNIFORM}/colorpalette.png")
        self.assertEqual(textures.replace(self.settings, self.mine, UNIFORM, "sleeves-color",
                                          self.png(5, 5))["note"], "fitted to 8x8")

    def test_replace_refuses_astc(self):
        with self.assertRaises(textures.TextureError) as err:
            textures.replace(self.settings, self.mine, UNIFORM, "mask", self.png(12, 12))
        self.assertIn("can't", str(err.exception))
        self.assertFalse(self.mine.exists())

    def test_replace_refuses_unknown_name_and_bad_png(self):
        with self.assertRaises(textures.TextureError):
            textures.replace(self.settings, self.mine, UNIFORM, "nope", self.png(16, 8))
        bad = self.root / "bad.png"
        bad.write_bytes(b"not a png")
        with self.assertRaises(textures.TextureError):
            textures.replace(self.settings, self.mine, UNIFORM, "jersey-color", bad)
        with self.assertRaises(textures.TextureError):
            textures.replace(self.settings, self.mine, "../x.TEX", "jersey-color", self.png(16, 8))
        self.assertFalse(self.mine.exists())

    def test_put_back_removes_png(self):
        textures.replace(self.settings, self.mine, UNIFORM, "jersey-color", self.png(16, 8))
        self.assertTrue(textures.put_back(self.mine, UNIFORM, "JERSEY-COLOR"))
        self.assertFalse((self.mine / "NSW").exists())
        self.assertFalse(textures.put_back(self.mine, UNIFORM, "jersey-color"))

    # pictures ------------------------------------------------------------------------------------------------
    def wait(self, pics, job):
        for _ in range(600):
            st = pics.status(job)
            if not st["running"]:
                return st
            time.sleep(0.05)
        self.fail("the pictures job never finished")

    @needs_numpy
    def test_pictures_job_progress_and_cache(self):
        pics = textures.Pictures()
        st = pics.thumbs(self.settings, UNIFORM)
        st = self.wait(pics, st["job"])
        self.assertEqual(st["error"], None)
        self.assertEqual(sorted(st["ready"]), list(range(7)))
        path = pics.picture(self.settings, UNIFORM, "thumb", 0)
        self.assertEqual(png.read_size(path), (16, 8))
        # a second request finds every picture in the cache: no worker
        with mock.patch.object(textures, "_start_worker") as start:
            again = pics.thumbs(self.settings, UNIFORM)
        start.assert_not_called()
        self.assertFalse(again["running"])
        self.assertEqual(sorted(again["ready"]), list(range(7)))

    def test_same_pack_joins_running_job(self):
        pics = textures.Pictures()
        gate = threading.Event()
        calls = []

        def slow(settings, job_path, on_line):
            calls.append(job_path)
            gate.wait(5)
            return {"ok": True, "failed": {}}
        with mock.patch.object(textures, "_start_worker", side_effect=slow):
            first = pics.thumbs(self.settings, UNIFORM)
            second = pics.thumbs(self.settings, UNIFORM)
            self.assertEqual(first["job"], second["job"])
            self.assertTrue(second["running"])
            gate.set()
            self.wait(pics, first["job"])
        self.assertEqual(len(calls), 1)

    def test_cache_keeps_folders_in_use_and_a_size_cap(self):
        root = textures._cache_root(self.settings)
        made = []
        for k in range(5):
            d = root / f"pack{k}"
            d.mkdir(parents=True)
            (d / "thumb-0.png").write_bytes(b"x" * 100)
            import os
            os.utime(d, (1000 + k, 1000 + k))
            made.append(d)
        with mock.patch.object(textures, "CACHE_KEEP", 3):
            textures._prune(self.settings, {made[0]})
        self.assertEqual([d.exists() for d in made], [True, False, False, True, True])
        with mock.patch.object(textures, "CACHE_BYTES", 250):
            textures._prune(self.settings, {made[0]})
        self.assertEqual([d.exists() for d in made], [True, False, False, False, True])

    def test_worker_failure_is_a_plain_error(self):
        pics = textures.Pictures()
        with mock.patch.object(textures, "_start_worker",
                               side_effect=textures.TextureError("The texture drawer could not start.")):
            st = self.wait(pics, pics.thumbs(self.settings, UNIFORM)["job"])
        self.assertEqual(st["error"], "The texture drawer could not start.")

    @needs_numpy
    def test_export_pack_writes_all_pngs(self):
        pics = textures.Pictures()
        st = self.wait(pics, pics.export(self.settings, UNIFORM, None)["job"])
        self.assertIsNone(st["error"])
        folder = self.exports / "NSW_UNIFORMS_AL_NYY_HOME_UNIFORM"
        names = sorted(p.name for p in folder.iterdir())
        self.assertIn("jersey-color.png", names)
        self.assertIn("jersey-color_mask.png", names)          # uniforms also give the alpha as a mask
        self.assertIn("Jersey-Color__3.png", names)            # a second texture of the same name
        self.assertIn("mask.png", names)                       # ASTC drawn too
        self.assertEqual(st["folder"], str(folder))
        again = self.wait(pics, pics.export(self.settings, UNIFORM, [0])["job"])
        self.assertEqual(again["folder"], str(folder) + " (2)")             # never over the first export
        one = self.wait(pics, pics.export(self.settings, PANTS, [0])["job"])
        self.assertEqual(sorted(p.name for p in Path(one["folder"]).iterdir()), ["pants-color.png",
                                                                                 "pants-color_mask.png"])


if __name__ == "__main__":
    unittest.main()
