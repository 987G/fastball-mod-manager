"""OBJ out and in (app/models/obj.py) and Bat Shapes (app/models/batshapes.py)."""
import math
import struct
import unittest

from app.models import batshapes, iff, modl, obj
from tests import model_fixtures as fx


class ObjTest(unittest.TestCase):
    def test_obj_round_trip(self):
        box = fx.box("box", 2.0)
        text = obj.write([dict(box, material="box_mat")], "box.mtl")
        self.assertIn("mtllib box.mtl", text)
        self.assertIn("usemtl box_mat", text)
        back = obj.read(text)
        self.assertEqual(len(back["positions"]), 24)
        self.assertEqual(len(back["triangles"]), 12)
        for got, want in zip(back["uvs"], box["uvs"]):
            self.assertAlmostEqual(got[0], want[0])
            self.assertAlmostEqual(got[1], want[1])      # v written as 1 - v and read back the same way
        self.assertIn("vt 0 1", text)                    # (0, 0) in the game is (0, 1) in the OBJ

    def test_obj_skips_hidden_triangles_and_offsets_meshes(self):
        a, b = fx.box("a"), fx.box("b")
        b = dict(b, triangles=b["triangles"] + [(0, 0, 0)])
        text = obj.write([a, b])
        faces = [ln for ln in text.splitlines() if ln.startswith("f ")]
        self.assertEqual(len(faces), 24)
        self.assertTrue(faces[12].startswith("f 25/25/25 "))

    def test_obj_polygons_fanned_negative_indices(self):
        text = "v 0 0 0\nv 1 0 0\nv 1 1 0\nv 0 1 0\nv 0 0 1\nf -5 -4 -3 -2\nf 1 2 5\n"
        back = obj.read(text)
        self.assertEqual(back["triangles"], [(0, 1, 2), (0, 2, 3), (0, 1, 4)])
        self.assertIsNone(back["uvs"])
        self.assertIsNone(back["normals"])

    def test_obj_refusals(self):
        for text in ("v 0 0 0\n", "v 0 0 0\nf 1 2 3\n", "v 0 x 0\nf 1 1 1\n", "v 0 0 0\nv 1 0 0\nv nan 0 0\nf 1 2 3\n"):
            with self.assertRaises(obj.ObjError):
                obj.read(text)

    def test_obj_refuses_numbers_out_of_range(self):
        tri = "v 0 0 0\nv 1 0 0\nv 0 1 0\n"
        for text in (tri + "vt nan 0\nf 1/1 2/1 3/1\n", tri + "vn inf 0 0\nf 1//1 2//1 3//1\n",
                     "v 0 0 0\nv 2e6 0 0\nv 0 1 0\nf 1 2 3\n", "v 0 0 0\nv 1e39 0 0\nv 0 1 0\nf 1 2 3\n",
                     tri + "vt 1e39 0\nf 1/1 2/1 3/1\n", tri + "vn 1e39 0 0\nf 1//1 2//1 3//1\n"):
            with self.assertRaises(obj.ObjError, msg=text) as err:
                obj.read(text)
            self.assertTrue(str(err.exception).endswith("."))
        self.assertEqual(len(obj.read("v 0 0 0\nv 9e5 0 0\nv 0 1 0\nf 1 2 3\n")["positions"]), 3)

    def test_mtl_names_png(self):
        text = obj.write_mtl({"bat": "bat-color.png", "plain": None})
        self.assertIn("newmtl bat\nKd 1 1 1\nmap_Kd bat-color.png", text)
        self.assertIn("newmtl plain\nKd 1 1 1\n", text)


class BatShapeTest(unittest.TestCase):
    def setUp(self):
        self.meshes = [fx.bat("bat", corners=16, rings=21), fx.bat("batGrip_Cross", corners=8, rings=5, z1=-0.3)]
        self.desc, self.geo = fx.model(self.meshes, "bat")

    def shaped(self, preset, thickness=1.0):
        m = modl.Model(self.desc, self.geo)
        self.assertEqual(batshapes.reshape(m, preset, thickness), 2)
        return modl.Model(*m.to_bytes())

    def test_presets_listed(self):
        self.assertEqual(set(batshapes.PRESETS), {"normal", "big_barrel", "wiffle", "fungo", "toothpick", "club"})
        for p in batshapes.PRESETS.values():
            self.assertTrue(p["label"] and p["about"].endswith("."))

    def test_shapes_keep_uvs_and_w(self):
        m = self.shaped("big_barrel")
        old, new = iff.read(self.geo), iff.read(m.to_bytes()[1])
        self.assertEqual(new[6].data, old[6].data)                      # UVs, byte for byte
        n = len(self.meshes[0]["positions"]) + len(self.meshes[1]["positions"])
        for k in range(n):                                              # w keeps the old length place
            self.assertEqual(new[2].data[k * 8 + 6:k * 8 + 8], old[2].data[k * 8 + 6:k * 8 + 8])
        prof_old = batshapes.profile(self.meshes[0]["positions"], -1.4, 1.45, 8)
        prof_new = batshapes.profile(m.decode(0)["positions"], -1.4, 1.45, 8)
        self.assertAlmostEqual(prof_new[0], prof_old[0], delta=2e-3)    # the knob end as it was
        self.assertAlmostEqual(prof_new[-1] / prof_old[-1], 1.5, delta=0.03)

    def test_normals_follow_the_shape(self):
        m = self.shaped("club")
        d = m.decode(0)
        for p, n in zip(d["positions"], d["normals"]):
            self.assertAlmostEqual(math.sqrt(sum(c * c for c in n)), 1.0, delta=4e-3)
        # where the club swells, the normals lean towards the knob (the surface faces back down the bat)
        mid = [n for p, n in zip(d["positions"], d["normals"]) if 0.2 < p[2] < 0.6]
        self.assertTrue(mid and all(n[2] < -0.05 for n in mid))

    def test_fungo_longer_from_the_hands(self):
        m = self.shaped("fungo")
        zs = [p[2] for p in m.decode(0)["positions"]]
        grip = -1.4 + batshapes.GRIP * 2.85
        self.assertAlmostEqual(max(zs), grip + (1.45 - grip) * 1.1, delta=4e-3)
        self.assertAlmostEqual(min(zs), grip + (-1.4 - grip) * 1.1, delta=4e-3)

    def test_wiffle_and_thickness(self):
        m = self.shaped("wiffle", 1.0)
        prof = batshapes.profile(m.decode(0)["positions"], -1.4, 1.45, 8)
        self.assertLess(max(prof[2:]), 0.045 * 1.2)
        thick = self.shaped("normal", 2.0)
        prof2 = batshapes.profile(thick.decode(0)["positions"], -1.4, 1.45, 8)
        prof0 = batshapes.profile(self.meshes[0]["positions"], -1.4, 1.45, 8)
        self.assertAlmostEqual(max(prof2) / max(prof0), 2.0, delta=0.01)

    def test_thickness_range(self):
        m = modl.Model(self.desc, self.geo)
        for bad in (0.4, 2.1, "1"):
            with self.assertRaises(batshapes.ShapeError):
                batshapes.reshape(m, "club", bad)
        with self.assertRaises(batshapes.ShapeError):
            batshapes.reshape(m, "baseball", 1.0)
        self.assertEqual(m.to_bytes(), (self.desc, self.geo))
        skinned = modl.Model(*fx.model([fx.box()], "skinned"))
        with self.assertRaises(batshapes.ShapeError):
            batshapes.reshape(skinned, "club", 1.0)


if __name__ == "__main__":
    unittest.main()
