"""ON A PLAYER (app/player3d.py): the mannequin's parts from the game's models, a uniform's textures by role, the
lettering from the uniform or another team. Synthetic models and packs only."""
import dataclasses
import json
import struct
import tempfile
import unittest
from pathlib import Path

from app import config, gamefiles, player3d, stadium3d
from app.models import modl
from tests import model_fixtures as fx
from tests.test_gamefiles import make_game
from tests.test_textures_screen import BC1, entry, pack_bytes

HOME = "NSW/UNIFORMS/NL/CIN/HOME"
NYY = "NSW/UNIFORMS/AL/NYY/HOME"


def two(rel, files):
    return {rel: files[0], rel[:-4] + ".0.MOD": files[1]}


def files(with_jersey=True):
    out = two(player3d.BODY, fx.model([fx.box("Arm_L"), fx.box("Arm_R"), fx.box("socksHi"), fx.box("Chain")],
                                      "skinned"))
    if with_jersey:
        out.update(two(player3d.JERSEY, fx.model([fx.box("jersey"), fx.box("sleeves")], "bat")))
    out.update(two(player3d.PANTS, fx.model([fx.box("pants")], "skinned")))
    out.update(two(player3d.CAP, fx.model([fx.box("cap")], "bat")))
    out[HOME + "/UNIFORM.TEX"] = pack_bytes([entry("jersey-color", BC1, 8, 8, 1, 1),
                                             entry("letters-color", BC1, 8, 8, 1, 2),
                                             entry("numbers-color", BC1, 8, 8, 1, 3)])
    out[HOME + "/PANTS.TEX"] = pack_bytes([entry("pants-color", BC1, 8, 8, 1, 4)])
    out["NSW/UNIFORMS/NL/CIN/CAPHELMET.TEX"] = pack_bytes([entry("cap-color", BC1, 8, 8, 1, 5)])
    out[NYY + "/UNIFORM.TEX"] = pack_bytes([entry("numbers-color", BC1, 8, 8, 1, 6),
                                            entry("letters-color", BC1, 8, 8, 1, 7)])
    return out


class PlayerTest(unittest.TestCase):
    def make(self, **kw):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        root = Path(self._tmp.name)
        game = make_game(root, files(**kw))
        self.settings = dataclasses.replace(config.Settings(), game=game, mods=root / "mods", state=root / "state")
        gamefiles.forget()
        stadium3d.forget()

    def test_player_parts_and_roles(self):
        self.make()
        roles = [(which, model.meshes[i].name, role) for model, i, role, which in player3d.parts(self.settings)]
        self.assertEqual(roles, [("MALEBODY24", "Arm_L", "skin"), ("MALEBODY24", "Arm_R", "skin"),
                                 ("MALEBODY24", "socksHi", "highsocks-color"),
                                 ("G4JERSEY_LEAN", "jersey", "jersey-color"),
                                 ("G4JERSEY_LEAN", "sleeves", "sleeves-color"),
                                 ("G4PANTS_LONG", "pants", "pants-color"), ("CAP", "cap", "cap-color")])
        blob = player3d.geometry(self.settings)
        head = json.loads(blob[8:8 + struct.unpack_from("<I", blob, 4)[0]])
        self.assertEqual([m["role"] for m in head["meshes"]][3], "jersey-color")
        self.assertEqual(head["meshes"][3]["uv2"], -1)        # the fixture's jersey has no UV_decal
        self.assertEqual(head["meshes"][0]["uv3"], -1)

    def test_uniform_textures_from_slot_then_team(self):
        self.make()
        u = player3d.uniform(self.settings, HOME)
        self.assertEqual(u["textures"]["jersey-color"], {"pack": HOME + "/UNIFORM.TEX", "index": 0, "mine": False})
        self.assertEqual(u["textures"]["cap-color"]["pack"], "NSW/UNIFORMS/NL/CIN/CAPHELMET.TEX")
        self.assertIsNone(u["textures"]["helmet-color"])
        self.assertEqual(u["lettering"]["letters-color"], {"pack": HOME + "/UNIFORM.TEX", "index": 1, "mine": False})
        with self.assertRaises(player3d.PlayerError):
            player3d.uniform(self.settings, "NSW/STADIUMS/CIN")

    def test_lettering_from_another_team(self):
        self.make()
        u = player3d.uniform(self.settings, HOME, letters_from=NYY)
        self.assertEqual(u["letters"], NYY)
        self.assertEqual(u["lettering"]["numbers-color"], {"pack": NYY + "/UNIFORM.TEX", "index": 0, "mine": False})
        self.assertEqual(u["textures"]["jersey-color"]["pack"], HOME + "/UNIFORM.TEX")   # the uniform stays

    def test_uniform_shows_the_mods_pictures(self):
        from app import mods
        self.make()
        folder = self.settings.mods / "My Uniforms"
        pack = folder / "textures" / HOME / "UNIFORM.TEX"
        pack.mkdir(parents=True)
        (folder / "mod.json").write_text(json.dumps({"name": "My Uniforms"}), encoding="utf-8")
        (pack / "jersey-color.png").write_bytes(b"mine")
        u = player3d.uniform(self.settings, HOME, mods_in_order=[mods._load(folder)])
        self.assertTrue(u["textures"]["jersey-color"]["mine"])
        self.assertFalse(u["textures"]["pants-color"]["mine"])
        self.assertFalse(u["lettering"]["numbers-color"]["mine"])

    def test_player_missing_model_says_so(self):
        self.make(with_jersey=False)
        with self.assertRaises(player3d.PlayerError) as cm:
            player3d.geometry(self.settings)
        self.assertEqual(str(cm.exception), player3d.MISSING)

    def test_uv_set_by_name(self):
        m = fx.box("b")
        m["uvs"] = [(u * 0.5, v) for u, v in m["uvs"]]
        model = modl.Model(*fx.model([m], "bat"))
        self.assertEqual(model.uv_set(0, "UV_color"), model.decode(0)["uvs"])
        self.assertEqual(len(model.uv_set(0, "UV_logo0")), 24)
        self.assertIsNone(model.uv_set(0, "UV_decal"))


if __name__ == "__main__":
    unittest.main()
