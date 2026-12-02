"""3D STADIUMS screen, manager side (app/stadium3d.py): parks, a scene's parts (helpers, roof, colour textures), where
the textures are, and the viewer's data built by a job and kept in the cache. Synthetic scenes and packs only."""
import dataclasses
import json
import struct
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from app import config, gamefiles, stadium3d, uniforms
from app.models import modl
from tests import model_fixtures as fx
from tests.test_gamefiles import make_game
from tests.test_textures_screen import ASTC, BC1, entry, pack_bytes

SCENE = "NSW/STADIUMS/NYY/SCENE.MOD"
OTHER = "NSW/STADIUMS/CIN/SCENE.MOD"


def two(rel, files):
    return {rel: files[0], rel[:-4] + ".0.MOD": files[1]}


def scene_files():
    parts = [fx.box("PHshell (1)"), fx.box("PHRoofClosed (1)", at=(0, 200, 0)), fx.box("PHdepthOnly"),
             fx.box("occlusion"), fx.box("PHdither (2)", at=(5, 0, 0))]
    out = two(SCENE, fx.model(parts, "prop"))
    out.update(two(OTHER, fx.model([fx.box("PHshell (1)")], "prop")))
    out["NSW/STADIUMS/NYY/PROPS/SIGN.MOD"] = b"x"                 # not a scene
    out["NSW/STADIUMS/BOS/SCENE.MOD"] = b"half a park"             # no SCENE.0.MOD: not listed
    out["NSW/STADIUMS/NYY/TEXTURES_COLOR.TEX"] = pack_bytes([entry("PHshell (1)-color", BC1, 8, 8, 1, 1),
                                                            entry("PHdither (2)-color", ASTC, 12, 12, 1, 2)])
    out["NSW/STADIUMS/COMMON/GRASS.TEX"] = pack_bytes([entry("PHRoofClosed (1)-color", BC1, 8, 8, 1, 3)])
    return out


class StadiumTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        self.game = make_game(self.root, scene_files())
        self.settings = dataclasses.replace(config.Settings(), game=self.game, mods=self.root / "mods",
                                            state=self.root / "state")
        gamefiles.forget()
        stadium3d.forget()

    def test_parks_from_index(self):
        self.assertEqual([p["id"] for p in stadium3d.parks(self.settings)], ["CIN", "NYY"])
        with self.assertRaises(stadium3d.StadiumError):
            stadium3d.info(self.settings, "BOS")

    def test_park_labels_never_a_bare_code(self):
        names = ("ARZ", "NYY", "OLD_NYY", "XYZ", "RTTS_MLB_OFFICE", "SAC")
        files = {f"NSW/STADIUMS/{p}/SCENE.MOD": b"x" for p in names}
        files.update({f"NSW/STADIUMS/{p}/SCENE.0.MOD": b"x" for p in names})
        files[uniforms.LIST] = json.dumps({"uniforms": [
            {"uniform_path": "NL/ARI", "assetname": "home", "dpy_name": "Home", "teamname": "Arizona Diamondbacks"},
            {"uniform_path": "AL/NYY", "assetname": "home", "dpy_name": "Home", "teamname": "New York Yankees"},
            {"uniform_path": "AL/OAK", "assetname": "home", "dpy_name": "Home", "teamname": "Athletics"},
            {"uniform_path": "AAA/SAC", "assetname": "home", "dpy_name": "Home", "teamname": "Sacramento River Cats"}]}
        ).encode()
        root = self.root / "labels"
        root.mkdir()
        settings = dataclasses.replace(self.settings, game=make_game(root, files))
        gamefiles.forget()
        got = {p["id"]: p["label"] for p in stadium3d.parks(settings)}
        self.assertEqual(got, {"ARZ": "Arizona Diamondbacks (ARZ)", "NYY": "New York Yankees (NYY)",
                               "OLD_NYY": "New York Yankees, old park (OLD_NYY)", "XYZ": "Park XYZ",
                               "RTTS_MLB_OFFICE": "Road to the Show: mlb office (RTTS_MLB_OFFICE)",
                               "SAC": "Athletics (SAC)"})   # an MLB park goes by its club (palette.PARKS)

    def test_roof_parts_by_group_and_texture(self):
        parts = stadium3d.info(self.settings, "nyy")["parts"]
        self.assertEqual([p["roof"] for p in parts], [False, True, False, False, False])
        self.assertTrue(stadium3d.is_roof("PHalpha (4)", "roof_truss1"))
        self.assertTrue(stadium3d.is_roof("PHRoofOpenAlpha (1)", "side_frames_day_basecolor"))
        self.assertFalse(stadium3d.is_roof("PHshell (3)", "concrete3"))

    def test_helper_parts_not_drawn(self):
        parts = stadium3d.info(self.settings, "NYY")["parts"]
        self.assertEqual([p["skip"] for p in parts], [False, False, True, True, False])
        self.assertTrue(stadium3d.is_helper("PHDepthOnly"))
        self.assertTrue(stadium3d.is_helper("PHgrassShadow"))
        self.assertFalse(stadium3d.is_helper("PHgrass"))

    def test_colour_falls_back_to_first_colour_texture(self):
        model = mock.Mock()
        model.colour_texture.return_value = None
        model.mesh_textures.return_value = ["gray_40", "flatnormalmap", "grass02-normal", "grass02", "turfpattrn3"]
        self.assertEqual(stadium3d.colour_of(model, 0), "grass02")
        model.mesh_textures.return_value = ["8080ff", "base_roughness"]
        self.assertIsNone(stadium3d.colour_of(model, 0))

    def test_pick_info_names_pack_index_writable(self):
        data = stadium3d.info(self.settings, "NYY")
        self.assertEqual(data["textures"]["PHshell (1)-color"],
                         {"pack": "NSW/STADIUMS/NYY/TEXTURES_COLOR.TEX", "index": 0, "writable": True,
                          "own": True, "mine": False})
        self.assertEqual(data["textures"]["PHdither (2)-color"]["writable"], False)        # ASTC: drawn, not written
        self.assertEqual(data["textures"]["PHRoofClosed (1)-color"]["pack"], "NSW/STADIUMS/COMMON/GRASS.TEX")
        self.assertIsNone(data["textures"]["occlusion-color"])
        picked = stadium3d.pick_info(self.settings, "NYY", 0)
        self.assertEqual((picked["texture"], picked["where"]["index"]), ("PHshell (1)-color", 0))
        with self.assertRaises(stadium3d.StadiumError):
            stadium3d.pick_info(self.settings, "NYY", 9)

    def _wait(self, scenes, st):
        end = time.monotonic() + 10
        while st["running"] and time.monotonic() < end:
            time.sleep(0.02)
            st = scenes.status(st["job"])
        return st

    def test_scene_job_builds_once_then_cached(self):
        scenes = stadium3d.Scenes()
        self.assertIsNone(stadium3d.cached(self.settings, "NYY"))
        st = self._wait(scenes, scenes.start(self.settings, "NYY"))
        self.assertIsNone(st["error"])
        path = stadium3d.cached(self.settings, "NYY")
        self.assertEqual(path.parent, self.root / "state" / "cache" / "stadiums")
        data = path.read_bytes()
        n = struct.unpack_from("<I", data, 4)[0]
        head = json.loads(data[8:8 + n])
        self.assertEqual([m["name"] for m in head["meshes"]], ["PHshell (1)", "PHRoofClosed (1)", "PHdither (2)"])
        self.assertEqual(head["cant"], 0)
        with mock.patch.object(stadium3d, "_read", side_effect=AssertionError("read again")):
            self.assertEqual(stadium3d.build(self.settings, "NYY"), path)            # the cache answers

    def test_scene_job_progress_and_error(self):
        scenes = stadium3d.Scenes()
        with mock.patch.object(stadium3d, "_read", side_effect=stadium3d.StadiumError("This park is stored in a way the manager can't read yet.")):
            st = self._wait(scenes, scenes.start(self.settings, "CIN"))
        self.assertFalse(st["running"])
        self.assertIn("can't read", st["error"])
        with self.assertRaises(stadium3d.StadiumError):
            scenes.status("nope")

    def test_emissive_partner_listed(self):
        real = modl.Model.mesh_textures

        def with_glow(model, i):
            names = real(model, i)
            return names + ["PHshell (1)_Emissive"] if names and names[0].startswith("PHshell (1)") else names
        with mock.patch.object(modl.Model, "mesh_textures", with_glow):
            data = stadium3d.info(self.settings, "NYY")
        self.assertEqual(data["parts"][0]["emissive"], "PHshell (1)_Emissive")
        self.assertIsNone(data["parts"][1]["emissive"])
        self.assertIn("PHshell (1)_Emissive", data["textures"])
        model = mock.Mock()
        model.mesh_textures.return_value = ["Sign_BaseColor", "Sign_Normal", "Sign_Emissive"]
        self.assertEqual(stadium3d.emissive_of(model, 0), "Sign_Emissive")
        model.mesh_textures.return_value = ["Sign_BaseColor", "defaultemissivemap"]
        self.assertIsNone(stadium3d.emissive_of(model, 0))   # the game's shared "no glow" map is no sign's own

    def test_layered_pictures_from_switched_on_mods(self):
        later = self._mod("B", {"PHshell (1)-color.png": b"b"})
        earlier = self._mod("A", {"phshell (1)-color.png": b"a", "PHdither (2)-color.png": b"a2"})
        found = stadium3d.mod_pictures([earlier, later], ["NSW/STADIUMS/NYY/TEXTURES_COLOR.TEX"])
        self.assertEqual(found[("NSW/STADIUMS/NYY/TEXTURES_COLOR.TEX", "phshell (1)-color")].read_bytes(), b"b")
        data = stadium3d.info(self.settings, "NYY", [earlier, later])
        self.assertTrue(data["textures"]["PHshell (1)-color"]["mine"])
        self.assertTrue(data["textures"]["PHdither (2)-color"]["mine"])
        self.assertFalse(data["textures"]["PHRoofClosed (1)-color"]["mine"])

    def _mod(self, name, pictures):
        from app import mods
        folder = self.root / "mods" / name
        pack = folder / "textures" / "NSW" / "STADIUMS" / "NYY" / "TEXTURES_COLOR.TEX"
        pack.mkdir(parents=True, exist_ok=True)
        (folder / "mod.json").write_text(json.dumps({"name": name}), encoding="utf-8")
        for n, data in pictures.items():
            (pack / n).write_bytes(data)
        return mods._load(folder)

    def test_odd_scene_file_says_why(self):
        geo = self.game / "game" / "romfs" / "NSW" / "STADIUMS" / "CIN" / "SCENE.0.MOD"
        geo.write_bytes(geo.read_bytes()[:300])
        gamefiles.forget()
        with self.assertRaises(stadium3d.StadiumError) as cm:
            stadium3d.info(self.settings, "CIN")
        self.assertIn("can't read", str(cm.exception))

    def test_cache_hit_marks_the_park_used(self):
        path = stadium3d.build(self.settings, "NYY")
        old = path.stat().st_mtime - 1000
        import os
        os.utime(path, (old, old))
        self.assertEqual(stadium3d.build(self.settings, "NYY"), path)
        self.assertGreater(path.stat().st_mtime, old + 500)   # kept by use, not by when it was made

    def test_parts_over_the_view_cap_are_counted_apart(self):
        desc, geo = fx.model([fx.box("a"), fx.box("b")], "prop")
        with mock.patch.object(stadium3d, "MAX_VIEW", 30):
            data, cant = stadium3d.blob(modl.Model(desc, geo), lambda m: True)
        head = json.loads(data[8:8 + struct.unpack_from("<I", data, 4)[0]])
        self.assertEqual((head["cant"], head["capped"]), (0, 1))

    def test_unreadable_part_left_out_and_counted(self):
        desc, geo = fx.model([fx.box("a"), fx.box("b")], "prop")
        model = modl.Model(desc, geo)
        real = model.decode

        def decode(i):
            if i == 1:
                raise modl.ModelError("no")
            return real(i)
        model.decode = decode
        data, cant = stadium3d.blob(model, lambda m: True)
        self.assertEqual(cant, 1)
        head = json.loads(data[8:8 + struct.unpack_from("<I", data, 4)[0]])
        self.assertEqual([m["name"] for m in head["meshes"]], ["a"])
        self.assertEqual(head["cant"], 1)


if __name__ == "__main__":
    unittest.main()
