"""Edits on a model (app/models/modl.py): hide, scale, replace, put back, and what they leave alone."""
import math
import struct
import unittest

from app.models import iff, modl
from tests import model_fixtures as fx


def chunk(data, tag):
    return next(c for c in iff.read(data) if c.tag == tag)


class EditTest(unittest.TestCase):
    def setUp(self):
        self.meshes = [fx.bat("bat"), fx.box("knob", 0.2, (0, 0, -1.5)), fx.box("cap", 0.3, (0, 0, 1.6))]
        self.desc, self.geo = fx.model(self.meshes, "bat")

    def model(self):
        return modl.Model(self.desc, self.geo)

    def test_hide_only_its_indices(self):
        m = self.model()
        m.hide(1)
        desc, geo = m.to_bytes()
        self.assertEqual(desc, self.desc)                     # nothing in the description changes
        old, new = chunk(self.geo, b"VOID_EBO"), chunk(geo, b"VOID_EBO")
        lo, hi = len(self.meshes[0]["triangles"]) * 6, (len(self.meshes[0]["triangles"]) + 12) * 6
        self.assertEqual(new.data[:lo], old.data[:lo])
        self.assertEqual(new.data[lo:hi], bytes(hi - lo))
        self.assertEqual(new.data[hi:], old.data[hi:])
        again = modl.Model(desc, geo)
        self.assertTrue(again.hidden(1))
        self.assertFalse(again.hidden(0) or again.hidden(2))

    def test_scale_keeps_w_and_uvs(self):
        m = self.model()
        before = m.decode(1)
        m.scale(1, 2.0, 1.0, 0.5)
        desc, geo = m.to_bytes()
        again = modl.Model(desc, geo)
        after = again.decode(1)
        c = (0.0, 0.0, -1.5)
        for p, q in zip(before["positions"], after["positions"]):
            self.assertAlmostEqual(q[0], c[0] + (p[0] - c[0]) * 2, delta=2e-3)
            self.assertAlmostEqual(q[2], c[2] + (p[2] - c[2]) * 0.5, delta=2e-3)
        self.assertEqual(after["uvs"], before["uvs"])
        pos = chunk(geo, b"VOID_VBO")
        n0 = len(self.meshes[0]["positions"])
        for k in range(24):                                   # position.w is the old z
            w = struct.unpack_from("<e", pos.data, (n0 + k) * 8 + 6)[0]
            self.assertAlmostEqual(w, self.meshes[1]["positions"][k][2], delta=2e-3)
        uv_old = iff.read(self.geo)[6].data
        uv_new = iff.read(geo)[6].data
        self.assertEqual(uv_new, uv_old)                      # the UV buffer, byte for byte
        for n in after["normals"]:
            self.assertAlmostEqual(math.sqrt(sum(x * x for x in n)), 1.0, delta=4e-3)
        b = again.meshes[1].bounds
        self.assertAlmostEqual(b[3] - b[0], 0.4, delta=3e-3)
        self.assertAlmostEqual(b[5] - b[2], 0.1, delta=3e-3)
        with self.assertRaises(modl.ModelError):
            m.scale(1, 0, 1, 1)
        with self.assertRaises(modl.ModelError):
            m.scale(1, -1, 1, 1)

    def test_replace_then_put_back_is_identical(self):
        m = self.model()
        new = fx.bat("thin", corners=6, rings=4)
        m.replace(0, new["positions"], new["normals"], new["uvs"], new["triangles"])
        desc, geo = m.to_bytes()
        changed = modl.Model(desc, geo)
        self.assertEqual(changed.meshes[0].vertices, 24)
        got = changed.decode(0)
        self.assertEqual(got["triangles"], [tuple(t) for t in new["triangles"]])
        self.assertAlmostEqual(got["positions"][7][2], new["positions"][7][2], delta=2e-3)
        changed.put_back(0, self.model())
        self.assertEqual(changed.to_bytes(), (self.desc, self.geo))

    def test_put_back_after_scale_is_identical(self):
        m = self.model()
        m.scale(2, 30, 30, 30)                  # grows the model's sphere too
        m.put_back(2, self.model())
        self.assertEqual(m.to_bytes(), (self.desc, self.geo))

    def test_later_meshes_move(self):
        m = self.model()
        before = [m.decode(i) for i in range(3)]
        new = fx.box("bigger")
        m.replace(1, new["positions"] * 2, None, None, new["triangles"] + [(t[0] + 24, t[1] + 24, t[2] + 24)
                                                                        for t in new["triangles"]])
        desc, geo = m.to_bytes()
        again = modl.Model(desc, geo)
        self.assertEqual(again.decode(0), before[0])
        self.assertEqual(again.decode(2), before[2])
        n0 = len(self.meshes[0]["positions"])
        self.assertEqual(again.meshes[2].streams[0].first, n0 + 48)
        t0 = len(self.meshes[0]["triangles"]) * 3
        self.assertEqual(again.meshes[2].lods, [(36, t0 + 72)])
        self.assertEqual(again.vbos[0].count, n0 + 48 + 24)
        self.assertEqual(again.ebo_counts[0], t0 + 72 + 36)
        drbl = chunk(desc, b"VOIDDRBL").data
        rec = again.meshes[2].streams[1].record
        self.assertEqual(struct.unpack_from("<I", drbl, rec)[0], (n0 + 48) * 8)   # first vertex x stride
        self.assertTrue(iff.same(desc) and iff.same(geo))

    def test_replace_writes_bit_length_of_new_count(self):
        m = self.model()                               # the knob: 24 corners (bit_length 5)
        grid = [(x * 0.01, y * 0.01, 0.0) for y in range(9) for x in range(9)]     # 81 corners (bit_length 7)
        tris = [(y * 9 + x, y * 9 + x + 1, y * 9 + x + 10) for y in range(8) for x in range(8)]
        m.replace(1, grid, None, None, tris)
        again = modl.Model(*m.to_bytes())
        for s in again.meshes[1].streams:
            self.assertEqual(struct.unpack_from("<I", again._drbl, s.record + 0x18)[0], 81 .bit_length())
        for s in again.meshes[2].streams:                # the next mesh keeps its own
            self.assertEqual(struct.unpack_from("<I", again._drbl, s.record + 0x18)[0], 24 .bit_length())
        again.put_back(1, self.model())
        self.assertEqual(again.to_bytes(), (self.desc, self.geo))

    def test_replace_with_three_float_normals(self):
        desc, geo = fx.model([fx.box("a"), fx.box("b")], "plain3")
        m = modl.Model(desc, geo)
        self.assertIsNone(m.why_not_editable())
        m.replace(0, [(0, 0, 0), (1, 0, 0), (0, 1, 0)], None, [(0, 0), (1, 0), (0, 1)], [(0, 1, 2)])
        again = modl.Model(*m.to_bytes())
        self.assertEqual(again.meshes[0].vertices, 3)
        self.assertEqual(again.decode(0)["normals"][0], (0.0, 0.0, 1.0))

    def test_replace_fit_to_original(self):
        m = self.model()
        big = fx.box("huge", 10.0, (5, 5, 5))
        m.replace(2, big["positions"], big["normals"], big["uvs"], big["triangles"], fit=True)
        b = modl.Model(*m.to_bytes()).meshes[2].bounds
        self.assertAlmostEqual(b[3] - b[0], 0.3, delta=3e-3)
        self.assertAlmostEqual((b[2] + b[5]) / 2, 1.6, delta=3e-3)

    def test_replace_keeps_prop_extras(self):
        desc, geo = fx.model([fx.box("a"), fx.box("b")], "prop")
        m = modl.Model(desc, geo)
        tri = {"positions": [(0, 0, 0), (1, 0, 0), (0, 1, 0)], "triangles": [(0, 1, 2)]}
        m.replace(0, tri["positions"], None, [(0, 0), (1, 0), (0, 1)], tri["triangles"])
        again = modl.Model(*m.to_bytes())
        pos = chunk(again.to_bytes()[1], b"VOID_VBO").data
        self.assertEqual(struct.unpack_from("<4f4B", pos, 20), (1.0, 0.0, 0.0, 0.0, 200, 100, 50, 255))
        uvs = iff.read(again.to_bytes()[1])[6].data
        self.assertEqual(struct.unpack_from("<2f", uvs, 4), (0.25, 0.75))      # the lightmap place it had
        self.assertEqual(again.decode(0)["normals"][0], (0.0, 0.0, 1.0))

    def test_replace_too_many_corners(self):
        m = self.model()
        many = [(float(k), 0.0, 0.0) for k in range(modl.MAX_VERTICES + 1)]
        with self.assertRaises(modl.ModelError):
            m.replace(1, many, None, None, [(0, 1, 2)])
        with self.assertRaises(modl.ModelError):
            m.replace(1, [(0, 0, 0)], None, None, [(0, 1, 2)])
        self.assertEqual(m.to_bytes(), (self.desc, self.geo))

    def test_replace_on_levels_of_detail(self):
        desc, geo = fx.model([fx.box("a"), fx.box("b")], "prop", lods=3)
        m = modl.Model(desc, geo)
        self.assertEqual(len(m.meshes[0].lods), 3)
        tri = fx.box("c", 2.0)
        m.replace(0, tri["positions"][:4], None, None, tri["triangles"][:2])
        again = modl.Model(*m.to_bytes())
        self.assertEqual(again.meshes[0].lods, [(6, 0)] * 3)
        self.assertEqual(again.meshes[1].lods, [(36, 6), (36, 42), (36, 78)])
        self.assertEqual(again.decode(1)["triangles"], modl.Model(desc, geo).decode(1)["triangles"])

    def test_skinned_model_refuses_edits(self):
        desc, geo = fx.model([fx.box()], "skinned")
        m = modl.Model(desc, geo)
        for edit in (lambda: m.hide(0), lambda: m.scale(0, 2, 2, 2),
                     lambda: m.replace(0, [(0, 0, 0)] * 3, None, None, [(0, 1, 2)])):
            with self.assertRaises(modl.ModelError) as err:
                edit()
            self.assertEqual(str(err.exception), modl.SKINNED_WHY)
        self.assertFalse(m.changed)

    def test_overlapping_meshes_refused(self):
        desc, geo = fx.model([fx.box("a"), fx.box("b")], "bat")
        m = modl.Model(desc, geo)
        m.meshes[1].streams[0].first = 10          # as if the second mesh shared corners with the first
        self.assertIn("share", m.why_not_editable())


if __name__ == "__main__":
    unittest.main()
