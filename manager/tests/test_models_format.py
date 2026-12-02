"""The model format (app/models/iff.py, modl.py reading): chunk lists, the game's padding, layouts, meshes, decoding."""
import math
import struct
import unittest

from app.models import iff, modl
from tests import model_fixtures as fx


class ChunkTest(unittest.TestCase):
    def test_read_chunks_and_container(self):
        desc, geo = fx.model([fx.box()], "prop")
        chunks = iff.read(desc)
        tags = [c.tag for c in chunks]
        self.assertEqual(tags[0], b"VOIDSOFS")
        self.assertEqual(tags[-1], b"STRGCMDL")
        self.assertTrue(all(c.inside for c in chunks[:-1]))
        self.assertFalse(chunks[-1].inside)
        g = iff.read(geo)
        self.assertEqual([c.tag for c in g][:3], [b"VOID_PAD", b"CLAS_VBO", b"VOID_VBO"])
        self.assertEqual(g[2].count, 24)

    def test_write_unchanged_is_identical(self):
        for kind in ("bat", "prop", "skinned"):
            desc, geo = fx.model([fx.box("a"), fx.box("b", 2.0)], kind)
            self.assertEqual(iff.write(iff.read(desc)), desc, kind)
            self.assertEqual(iff.write(iff.read(geo)), geo, kind)
            self.assertTrue(iff.same(desc) and iff.same(geo))

    def test_buffer_tails_and_gaps(self):
        desc, geo = fx.model([fx.box()], "bat")           # 24 corners x 8 = 192 bytes, a multiple of 16
        chunks = iff.read(geo)
        vbo = chunks[2]
        self.assertEqual(vbo.data[192:208], bytes(16))      # a whole 16 zero bytes after vertices that end on 16
        self.assertEqual(set(vbo.data[208:]), {0xAD})       # then 0xAD up to the next buffer's boundary
        contents = {2: vbo.data[:192], 4: chunks[4].data[:72]}   # 36 indices
        self.assertEqual(iff.write(chunks, contents), geo)
        out = iff.write(chunks)
        pos = 16
        for c in iff.read(out):
            if c.tag in (b"VOID_VBO", b"VOID_EBO", b"CLAS_VBO", b"CLAS_EBO"):
                self.assertEqual((pos + 16) % 256, 0, c.name)
            pos += 16 + len(c.data)
        self.assertEqual(iff.buffer_tail(b"VOID_VBO", 20), 12)
        self.assertEqual(iff.buffer_tail(b"VOID_EBO", 32), 0)
        self.assertEqual(iff.buffer_tail(b"VOID_EBO", 34), 14)

    def test_not_a_model_refused(self):
        with self.assertRaises(iff.IffError):
            iff.read(b"TX12NSW\0" + bytes(40))
        desc, _ = fx.model([fx.box()], "bat")
        with self.assertRaises(iff.IffError):
            iff.read(desc[:200])
        self.assertFalse(iff.same(b"nope"))

    def test_old_layout_not_same(self):
        desc, _ = fx.model([fx.box()], "bat")
        chunks = iff.read(desc)
        # the older layout puts CLAS_VBO's data off the 256-byte boundary: written again it moves, so not "same"
        old = bytearray(b"IFF0MODL" + bytes(8))
        for c in chunks:
            old += c.tag + struct.pack("<II", c.count, len(c.core())) + c.core()
        struct.pack_into("<I", old, 12, len(old) - 16)
        self.assertFalse(iff.same(bytes(old)))


class ModelReadTest(unittest.TestCase):
    def setUp(self):
        self.bat = fx.bat()
        self.box = fx.box("knob", 0.2, (0, 0, -1.5))
        self.desc, self.geo = fx.model([self.bat, self.box], "bat")
        self.m = modl.Model(self.desc, self.geo)

    def test_layouts_and_formats(self):
        self.assertEqual(len(self.m.layouts), 1)
        lay = self.m.layouts[0]
        self.assertEqual(lay.name, "Bat")
        self.assertEqual([b.stride for b in lay.buffers], [8, 8, 8])
        nrm = lay.buffers[1].find("NORMAL")
        self.assertEqual((nrm.kind, nrm.offset, nrm.size), ("packed", 0, 4))
        prop = modl.Model(*fx.model([fx.box()], "prop")).layouts[0]
        self.assertEqual([b.stride for b in prop.buffers], [20, 16, 12])
        self.assertEqual(prop.buffers[0].find("COLOR").kind, "unorm8")
        self.assertFalse(prop.skinned)
        self.assertTrue(modl.Model(*fx.model([fx.box()], "skinned")).layouts[0].skinned)
        odd = modl.parse_layouts('<InputLayout name="X"><BufferDesc name="B"><AttributeDesc name="P" '
                                 'semantic="POSITION"><ComponentDesc format="kSInt_Compressed"/></AttributeDesc>'
                                 '</BufferDesc></InputLayout>')
        self.assertEqual(odd[0].buffers[0].stride, 0)

    def test_meshes_names_lods_textures(self):
        m = self.m
        self.assertEqual([x.name for x in m.meshes], ["bat", "knob"])
        self.assertEqual(m.meshes[0].vertices, len(self.bat["positions"]))
        self.assertEqual(m.meshes[1].streams[0].first, len(self.bat["positions"]))
        self.assertEqual(m.meshes[1].lods, [(36, len(self.bat["triangles"]) * 3)])
        self.assertEqual(m.mesh_textures(0), ["bat-color", "shared-normal"])
        self.assertEqual(m.colour_texture(1), "knob-color")
        self.assertIsNone(m.why_not_editable())
        self.assertTrue(m.writable)

    def test_decode_positions_normals_uvs(self):
        d = self.m.decode(0)
        self.assertEqual(len(d["positions"]), len(self.bat["positions"]))
        for got, want in zip(d["positions"], self.bat["positions"]):
            for a, b in zip(got, want):
                self.assertAlmostEqual(a, b, delta=2e-3)           # halves
        for n in d["normals"]:
            self.assertAlmostEqual(math.sqrt(sum(c * c for c in n)), 1.0, delta=4e-3)
        self.assertEqual(d["triangles"], [tuple(t) for t in self.bat["triangles"]])
        self.assertAlmostEqual(d["uvs"][5][0], self.bat["uvs"][5][0], delta=1e-3)
        knob = self.m.decode(1)
        self.assertEqual(max(max(t) for t in knob["triangles"]), 23)    # the mesh's own numbering
        self.assertAlmostEqual(knob["positions"][0][2], -1.6, delta=2e-3)

    def test_pack10_round_trip(self):
        for v in ((1.0, 0.0, 0.0, 0), (-1.0, 0.5, -0.25, 3), (0.0, -0.002, 0.999, 1)):
            x, y, z, w = modl.unpack10(modl.pack10(*v))
            self.assertAlmostEqual(x, v[0], delta=1 / 511)
            self.assertAlmostEqual(y, v[1], delta=1 / 511)
            self.assertAlmostEqual(z, v[2], delta=1 / 511)
            self.assertEqual(w, v[3])
        self.assertEqual(modl.unpack10(0x3FF)[0], -1 / 511)

    def test_two_files_that_dont_belong_together(self):
        other_desc, _ = fx.model([fx.box(), fx.box("b")], "bat")
        with self.assertRaises(modl.ModelError):
            modl.Model(other_desc, self.geo)

    def test_skinned_reads_but_is_not_editable(self):
        m = modl.Model(*fx.model([fx.box()], "skinned"))
        self.assertEqual(len(m.decode(0)["positions"]), 24)
        self.assertEqual(m.why_not_editable(), modl.SKINNED_WHY)


if __name__ == "__main__":
    unittest.main()
