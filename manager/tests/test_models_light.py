"""Where a park's parts get their baked light (app/models/light.py): the bindings file, its keys, and the 3D STADIUMS
answer that names the lighting texture, the place in it and the part's shine texture. Synthetic files only."""
import dataclasses
import struct
import tempfile
import unittest
from pathlib import Path

from app import config, gamefiles, stadium3d
from app.models import light, modl
from app.tex.tx12 import mip_size
from tests import model_fixtures as fx
from tests.test_gamefiles import make_game
from tests.test_textures_screen import BC1, entry, pack_bytes
from tests.test_tex_tx12 import make_pack, rand, spec, stored

PARK = "NSW/STADIUMS/NYY/"
AT = PARK + "FLUX_LIGHTMAPS_BINDINGS.FBN"


def bindings(rows):
    """rows: [(atlas, scale u, scale v, offset u, offset v, key)], laid out as the game's file is."""
    head = b"FluxBinaryFileV1" + bytes(16) + struct.pack("<II", 2, 0x30) + bytes(24)
    names = (b"LightmapBindingsHeaderv1\0" + b"LightmapBindingsDatav1\0").ljust(0x34, b"\0")
    out = bytearray((head + names).ljust(0x74, b"\0"))
    out[0x70:0xA0] = bytes(0x30)
    struct.pack_into("<I", out, 0x74, 0xA0)
    struct.pack_into("<I", out, 0x78, 0x10)
    struct.pack_into("<III", out, 0x88, 1, 0xB0, 0)
    struct.pack_into("<I", out, 0x90, 32 * len(rows))
    out += struct.pack("<I", len(rows)) + bytes(12)
    for atlas, su, sv, ou, ov, key in rows:
        out += struct.pack("<HH4fIQ", atlas, 0xFDFD, su, sv, ou, ov, 0xFDFDFDFD, key)
    return bytes(out)


class LightTest(unittest.TestCase):
    def test_keys_are_the_games(self):
        self.assertEqual(light.key(0), 0x25783E121A0F35C6)
        self.assertEqual(light.key(1), 0x8852FA5928A52798)
        self.assertEqual(light.key(87), 0xAA35AAEA75149AAE)

    def test_bindings_read(self):
        got = light.read(bindings([(0, .25, .25, .5, .25, light.key(1)), (3, .25, 1, .75, 0, 12345)]))
        self.assertEqual(got[light.key(1)], (0, .25, .25, .5, .25))
        self.assertEqual(len(got), 2)

    def test_damaged_bindings_are_refused(self):
        good = bindings([(0, 1, 1, 0, 0, light.key(0))])
        many = good[:0xA0] + struct.pack("<I", 1 << 30) + good[0xA4:]
        for bad in (b"", b"x" * 400, good[:0xA0], good[:-1], many):
            with self.assertRaises(light.LightError):
                light.read(bad)

    def test_place_is_the_parts_own_corner_of_the_atlas(self):
        m = fx.box("PHshell (1)")
        n = len(m["positions"])
        m["light"] = [(0.5, 0.25) if k % 2 else (1.0, 0.5) for k in range(n)]
        model = modl.Model(*fx.model([fx.box("PHshell (0)"), m], "prop"))
        found = light.places(model, light.read(bindings([(2, .25, .5, .5, .5, light.key(1))])))
        self.assertEqual(list(found), [1])                         # part 0 is not in the file
        self.assertEqual(found[1], (2, .625, .625, .75, .75))

    def test_place_stays_inside_the_parts_own_share(self):
        m = fx.box("PHshell (1)")
        m["light"] = [(-20.0, 0.0) if k % 2 else (27.0, 1.0) for k in range(len(m["positions"]))]   # the Kingdome has one
        model = modl.Model(*fx.model([m], "prop"))
        self.assertEqual(light.places(model, {light.key(0): (0, .25, .25, .5, .25)})[0], (0, .5, .25, .75, .5))


class StadiumLightTest(unittest.TestCase):
    def park(self, files):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        a = fx.box("PHshell (1)")
        n = len(a["positions"])
        a["light"] = [(0.0, 0.0) if k % 2 else (1.0, 1.0) for k in range(n)]
        desc, geo = fx.model([a, fx.box("PHshell (2)")], "prop")
        every = {PARK + "SCENE.MOD": desc, PARK + "SCENE.0.MOD": geo,
                 PARK + "TEXTURES_COLOR.TEX": pack_bytes([entry("PHshell (1)-color", BC1, 8, 8, 1, 1)])}
        every.update(files)
        settings = dataclasses.replace(config.Settings(), game=make_game(root, every), mods=root / "mods",
                                       state=root / "state")
        gamefiles.forget()
        stadium3d.forget()
        return stadium3d.info(settings, "NYY")["parts"]

    def lit(self):
        """atlas_0_a, 32x16, with noise for light: what it shows does not matter, and the manager's own Python (GitHub's
        too) has no numpy to make a picture with."""
        data = rand(1, 2 * mip_size(0x15, 32, 16))
        with tempfile.TemporaryDirectory() as tmp:
            made = make_pack(Path(tmp) / "x.TEX", [spec("atlas_0_a", 0x15, 32, 16, 1, [(0, 1, stored(data))], data=data, layers=2)])
            return made if isinstance(made, bytes) else Path(made).read_bytes()

    def test_part_names_its_light(self):
        parts = self.park({AT: bindings([(0, .5, .5, .5, 0, light.key(0))]), PARK + "FLUX_LIGHTMAPS.TEX": self.lit()})
        self.assertEqual(parts[0]["light"], {"pack": PARK + "FLUX_LIGHTMAPS.TEX", "index": 0, "texture": "atlas_0_a",
                                             "box": [16, 0, 32, 8]})
        self.assertIsNone(parts[1]["light"])

    def test_no_or_broken_bindings_just_name_no_light(self):
        for files in ({}, {AT: b"x"}, {AT: bindings([(9, .5, .5, .5, 0, light.key(0))]),
                                      PARK + "FLUX_LIGHTMAPS.TEX": self.lit()}):
            self.assertEqual([p["light"] for p in self.park(files)], [None, None])

    def test_shine_texture_is_named(self):
        from unittest import mock
        model = mock.Mock()
        model.mesh_textures.return_value = ["sign_basecolor", "sign_roughness", "gray_0", "sign_normal"]
        self.assertEqual(stadium3d.shine_of(model, 0), "sign_roughness")
        model.mesh_textures.return_value = ["concrete01", "gray_81", "oak_normal"]
        self.assertIsNone(stadium3d.shine_of(model, 0))


if __name__ == "__main__":
    unittest.main()
