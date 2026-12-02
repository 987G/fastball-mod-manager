"""3D MODELS screen, manager side (app/models3d.py): catalog, listing, info, the viewer's data, textures, edits, and
"My Models" apart from "My Game Files". Synthetic models (tests/model_fixtures.py) in a synthetic game."""
import dataclasses
import json
import struct
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from app import config, gamefiles, models3d, saving, textures
from app.models import modl
from tests import model_fixtures as fx
from tests.test_gamefiles import make_game
from tests.test_tex_tx12 import chain, make_pack, rand, spec, stored

BC1 = 0x0D
BAT = "NSW/OBJECTS/G4GAMEBAT.MOD"
BALL = "NSW/STADIUMS/PROPS/BALL.MOD"
SHOE = "NSW/CHARACTERS/ACCESSORIES/SHOES/SHOE_A.MOD"
BODY = "NSW/CHARACTERS/MASTERFILES/BODIES/STANDARDMALE/MALEBODY24.MOD"
GLOVE = "NSW/CHARACTERS/MASTERFILES/BODIES/STANDARDMALE/G4GLOVECATCHER_L.MOD"
CAP = "NSW/CHARACTERS/MASTERFILES/CAP.MOD"
SCENE = "NSW/STADIUMS/NYY/SCENE.MOD"
SIGN = "NSW/STADIUMS/NYY/PROPS/SIGN.MOD"


def entry(name, seed):
    data = rand(seed, sum(chain(BC1, 8, 8, 1)))
    return spec(name, BC1, 8, 8, 1, [(0, 1, stored(data))], data=data)


def pack_bytes(names):
    with tempfile.TemporaryDirectory() as tmp:
        return make_pack(Path(tmp) / "x.TEX", [entry(n, k) for k, n in enumerate(names)])


def two(rel, files):
    return {rel: files[0], rel[:-4] + ".0.MOD": files[1]}


def game_files():
    out = {}
    out.update(two(BAT, fx.model([fx.bat("bat"), fx.bat("bat_Torpedo", z1=1.5)], "bat")))
    out.update(two(BALL, fx.model([fx.box("ball", 0.24)], "prop")))
    out.update(two(SHOE, fx.model([fx.box("shoe")], "skinned")))
    out.update(two(BODY, fx.model([fx.box("body")], "skinned")))
    out.update(two(GLOVE, fx.model([fx.box("glove")], "skinned")))
    out.update(two(CAP, fx.model([fx.box("cap")], "bat")))
    out.update(two(SCENE, fx.model([fx.box("scene")], "prop")))
    out.update(two(SIGN, fx.model([fx.box("sign")], "prop")))
    out["NSW/STADIUMS/PROPS/ODD.MOD"] = b"only the description"
    out["NSW/OBJECTS/G4BATTEXTURES.TEX"] = pack_bytes(["bat-color", "bat_Torpedo-color"])
    out["NSW/STADIUMS/PROPS/BALL.TEX"] = pack_bytes(["ball-color"])
    out["NSW/STADIUMS/NYY/OTHER.TEX"] = pack_bytes(["sign-color"])
    return out


class ModelsTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        self.game = make_game(self.root, game_files())
        self.settings = dataclasses.replace(config.Settings(), game=self.game, mods=self.root / "mods",
                                            state=self.root / "state")
        self.mine = self.root / "mods" / "My Models" / "romfs"
        gamefiles.forget()
        models3d.forget()

    def test_catalog_groups(self):
        cat = models3d.catalog(self.settings)
        counts = {g["id"]: g["count"] for g in cat["groups"]}
        self.assertEqual(counts, {"bats": 1, "balls": 1, "gear": 3, "bodies": 1, "props": 1, "other": 0})
        self.assertEqual(cat["bat"], BAT)
        self.assertEqual(models3d.group_of(SCENE), None)          # a stadium's scene: the stadium view's
        self.assertEqual(models3d.group_of("NSW/OBJECTS/G4GAMEBAT.0.MOD"), None)

    def test_listing_search_and_paging(self):
        gear = models3d.listing(self.settings, "gear", "", 0)
        self.assertEqual([r["name"] for r in gear["models"]], ["SHOE_A", "G4GLOVECATCHER_L", "CAP"])
        found = models3d.listing(self.settings, "", "props ball", 0)
        self.assertEqual([r["path"] for r in found["models"]], [BALL])
        page = models3d.listing(self.settings, "gear", "", 1, limit=1)
        self.assertEqual((page["total"], len(page["models"]), page["more"]), (3, 1, True))
        with self.assertRaises(models3d.ModelsError):
            models3d.listing(self.settings, "zzz", "", 0)

    def test_info_meshes_textures_and_why(self):
        got = models3d.info(self.settings, BAT, None)
        self.assertEqual([m["name"] for m in got["meshes"]], ["bat", "bat_Torpedo"])
        self.assertTrue(got["editable"] and got["bat"])
        self.assertEqual(got["textures"]["bat-color"], {"pack": "NSW/OBJECTS/G4BATTEXTURES.TEX", "index": 0})
        self.assertEqual(got["textures"]["bat_Torpedo-color"]["index"], 1)
        ball = models3d.info(self.settings, BALL, None)
        self.assertEqual(ball["textures"]["ball-color"]["pack"], "NSW/STADIUMS/PROPS/BALL.TEX")
        sign = models3d.info(self.settings, SIGN, None)        # a pack above the model's folder
        self.assertEqual(sign["textures"]["sign-color"]["pack"], "NSW/STADIUMS/NYY/OTHER.TEX")
        shoe = models3d.info(self.settings, SHOE, None)
        self.assertEqual((shoe["editable"], shoe["why"]), (False, modl.SKINNED_WHY))
        self.assertEqual(shoe["textures"], {"shoe-color": None})
        with self.assertRaises(models3d.ModelsError):
            models3d.info(self.settings, "NSW/STADIUMS/PROPS/ODD.MOD", None)
        with self.assertRaises(models3d.ModelsError):
            models3d.info(self.settings, "NSW/OBJECTS/G4BATTEXTURES.TEX", None)

    def test_geometry_blob(self):
        blob = models3d.geometry(self.settings, BALL)
        self.assertEqual(blob[:4], b"MDL1")
        n = struct.unpack_from("<I", blob, 4)[0]
        head = json.loads(blob[8:8 + n])
        data = blob[8 + n:]
        self.assertEqual((8 + n) % 4, 0)
        m = head["meshes"][0]
        self.assertEqual((m["vertices"], m["triangles"], m["hidden"]), (24, 12, False))
        x = struct.unpack_from("<3f", data, m["pos"])
        self.assertAlmostEqual(abs(x[0]), 0.12, delta=1e-6)
        idx = struct.unpack_from("<36H", data, m["idx"])
        self.assertEqual(max(idx), 23)
        self.assertAlmostEqual(head["bounds"][3], 0.12, delta=1e-6)
        self.assertIs(models3d.geometry(self.settings, BALL), blob)          # kept while the files are the same

    def test_load_prefers_mod_copy(self):
        made = models3d.check_edit(self.settings, None, BALL, "scale", {"mesh": 0, "x": 2, "y": 2, "z": 2})
        self.assertTrue(models3d.put_edit(self.mine, made))
        mine, from_mod = models3d.load(self.settings, BALL, self.mine, mine=True)
        self.assertTrue(from_mod)
        self.assertAlmostEqual(mine.meshes[0].bounds[3], 0.24, delta=1e-3)
        game, from_mod = models3d.load(self.settings, BALL, self.mine)
        self.assertFalse(from_mod)
        self.assertAlmostEqual(game.meshes[0].bounds[3], 0.12, delta=1e-3)
        # the next edit starts from the mod's copy
        made = models3d.check_edit(self.settings, self.mine, BALL, "scale", {"mesh": 0, "x": 0.5, "y": 1, "z": 1})
        again = modl.Model(made[2], made[3])
        self.assertAlmostEqual(again.meshes[0].bounds[3], 0.12, delta=1e-3)
        self.assertAlmostEqual(again.meshes[0].bounds[4], 0.24, delta=1e-3)

    def test_edit_result_equal_to_game_removes_part(self):
        made = models3d.check_edit(self.settings, None, BALL, "hide", {"mesh": 0})
        models3d.put_edit(self.mine, made)
        self.assertTrue((self.mine / BALL).is_file() and (self.mine / (BALL[:-4] + ".0.MOD")).is_file())
        made = models3d.check_edit(self.settings, self.mine, BALL, "revert", {"mesh": 0})
        self.assertIsNone(made[2])
        self.assertFalse(models3d.put_edit(self.mine, made))
        self.assertFalse((self.mine / BALL).exists() or (self.mine / (BALL[:-4] + ".0.MOD")).exists())

    def test_edit_refusals(self):
        for rel, op, body in ((SHOE, "hide", {"mesh": 0}), (BALL, "hide", {"mesh": 5}),
                              (BALL, "scale", {"mesh": 0, "x": "2", "y": 1, "z": 1}), (BALL, "fly", {}),
                              (BALL, "bat-shape", {"preset": "club"}), (BAT, "bat-shape", {"preset": "nope"}),
                              (BALL, "replace", {"mesh": 0})):
            with self.assertRaises(models3d.ModelsError, msg=op):
                models3d.check_edit(self.settings, None, rel, op, body)
        bad = self.root / "bad.obj"
        bad.write_text("v 0 0 0\n", encoding="utf-8")
        with self.assertRaises(models3d.ModelsError):
            models3d.check_edit(self.settings, None, BALL, "replace", {"mesh": 0}, bad)
        self.assertFalse(self.mine.exists())

    def test_replace_and_bat_shape(self):
        up = self.root / "tri.obj"
        up.write_text("v 0 0 0\nv 1 0 0\nv 0 1 0\nvt 0 0\nvt 1 0\nvt 0 1\nf 1/1 2/2 3/3\n", encoding="utf-8")
        made = models3d.check_edit(self.settings, None, BALL, "replace", {"mesh": 0, "fit": True}, up)
        m = modl.Model(made[2], made[3])
        self.assertEqual(m.meshes[0].vertices, 3)
        self.assertAlmostEqual(m.meshes[0].bounds[3] - m.meshes[0].bounds[0], 0.24, delta=1e-3)
        made = models3d.check_edit(self.settings, None, BAT, "bat-shape", {"preset": "big_barrel", "thickness": 1.2})
        self.assertEqual(made[:2], (BAT, BAT[:-4] + ".0.MOD"))
        self.assertGreater(modl.Model(made[2], made[3]).meshes[0].bounds[3],
                           modl.Model(*fx.model([fx.bat("bat")], "bat")).meshes[0].bounds[3] * 1.5)

    def test_saving_models_and_files_apart(self):
        def mod(name, workspace):
            folder = self.root / "mods" / name
            folder.mkdir(parents=True)
            return SimpleNamespace(id=name, name=name, folder=folder, textures=None, romfs=None, workspace=workspace,
                                   files=None, runtime=False, server=False)
        files = mod("My Game Files", "Other")
        from unittest import mock
        with mock.patch.object(saving, "editable", lambda s, all_mods: all_mods):
            t = saving.target(self.settings, "models", [files])
            self.assertEqual((t.name, t.created), ("My Models", True))
            made = json.loads((t.folder / "mod.json").read_text(encoding="utf-8"))
            self.assertEqual((made["name"], made["workspace"]), ("My Models", "Other"))
            models = SimpleNamespace(**dict(vars(files), id="My Models", name="My Models", folder=t.folder))
            self.assertEqual(saving.target(self.settings, "models", [files, models]).mod_id, "My Models")
            self.assertEqual(saving.target(self.settings, "files", [models, files]).mod_id, "My Game Files")
            self.assertIsNone(saving.peek(self.settings, "files", [models]))

    def test_put_edit_failure_keeps_the_earlier_pair(self):
        from unittest import mock
        first = models3d.check_edit(self.settings, None, BALL, "scale", {"mesh": 0, "x": 2, "y": 2, "z": 2})
        models3d.put_edit(self.mine, first)
        before = ((self.mine / BALL).read_bytes(), (self.mine / (BALL[:-4] + ".0.MOD")).read_bytes())
        second = models3d.check_edit(self.settings, self.mine, BALL, "hide", {"mesh": 0})
        order = []
        real = models3d._replace

        def flaky(src, dest):
            order.append(Path(dest).name)
            if len(order) == 2:                    # NAME.MOD, after NAME.0.MOD is already in
                raise OSError("disk full")
            real(src, dest)
        with mock.patch.object(models3d, "_replace", flaky):
            with self.assertRaises(OSError):
                models3d.put_edit(self.mine, second)
        self.assertEqual(order, ["BALL.0.MOD", "BALL.MOD"])
        self.assertEqual(((self.mine / BALL).read_bytes(), (self.mine / (BALL[:-4] + ".0.MOD")).read_bytes()), before)
        self.assertEqual(sorted(p.name for p in (self.mine / BALL).parent.iterdir()), ["BALL.0.MOD", "BALL.MOD"])
        order.clear()
        put = models3d.check_edit(self.settings, None, SIGN, "hide", {"mesh": 0})
        with mock.patch.object(models3d, "_replace", flaky):   # no earlier pair: nothing stays
            with self.assertRaises(OSError):
                models3d.put_edit(self.mine, put)
        self.assertEqual(list((self.mine / SIGN).parent.iterdir()), [])

    def test_stale_bak_never_restored(self):
        from unittest import mock
        folder = self.mine / BALL.rsplit("/", 1)[0]
        folder.mkdir(parents=True)
        (folder / "BALL.MOD.bak").write_bytes(b"stale")             # left by an earlier crash
        (folder / "BALL.0.MOD.bak").write_bytes(b"stale")
        made = models3d.check_edit(self.settings, None, BALL, "hide", {"mesh": 0})
        real, calls = models3d._replace, []

        def flaky(src, dest):
            calls.append(dest)
            if len(calls) == 2:
                raise OSError("disk full")
            real(src, dest)
        with mock.patch.object(models3d, "_replace", flaky):
            with self.assertRaises(OSError):
                models3d.put_edit(self.mine, made)
        self.assertEqual(list(folder.iterdir()), [])                 # no stale pair came back, no .bak left
        models3d.put_edit(self.mine, made)
        self.assertEqual(sorted(p.name for p in folder.iterdir()), ["BALL.0.MOD", "BALL.MOD"])

    def test_colliding_texture_names_get_numbers(self):
        names = models3d._FileNames()
        self.assertEqual([names.of(x) for x in ("a:b", "a?b", "a:b", "A_B")], ["a_b", "a_b_2", "a_b", "A_B_3"])

    def test_failed_export_leaves_no_folder(self):
        from unittest import mock
        exports = self.root / "exports"
        with mock.patch.object(models3d, "exports_root", return_value=exports), \
                mock.patch.object(models3d.obj, "write", side_effect=OSError("disk full")):
            ex = models3d.Exports()
            def no_pictures(*a):
                raise textures.TextureError("none here")
            st = ex.start(self.settings, SimpleNamespace(one=no_pictures), BALL, None)
            while st["running"]:
                st = ex.status(st["job"])
        self.assertEqual(st["error"], "The export could not be written.")
        self.assertEqual(list(exports.iterdir()), [])

    def test_safe_file_names(self):
        self.assertEqual(models3d._safe("../a:b*c?.png"), "_a_b_c_.png")
        self.assertEqual(models3d._safe(".."), "texture")

    def test_counts_bigger_than_their_chunks(self):
        from app.models import iff
        desc, geo = fx.model([fx.box("a"), fx.box("b")], "bat")
        chunks = iff.read(desc)
        for c in chunks:
            if c.tag == b"STRGDGRP":
                c.data = struct.pack("<I", 0xFFFFFF) + c.data[4:]
            if c.tag == b"INT0DGRP":
                c.data = struct.pack("<I", 0xFFFFFF) + c.data[4:]      # first group: "many" far past the meshes
            if c.tag == b"STRGTEXN":
                c.count = 0xFFFFFF
        m = modl.Model(iff.write(chunks), geo)
        self.assertEqual(len(m.meshes), 2)
        self.assertLessEqual(len(m.textures), 8)        # the names the chunk holds (and its padding), no more

    def test_model_picture_kind(self):
        pics = textures.Pictures()
        with self.assertRaises(textures.TextureError):
            pics.one(self.settings, "NSW/STADIUMS/PROPS/BALL.TEX", "huge", 0)
        seen = {}
        pics._run = lambda settings, job, rel, items, ready: seen.update(items=items)
        pics.one(self.settings, "NSW/STADIUMS/PROPS/BALL.TEX", "model", 0)
        item = seen["items"][0]
        self.assertEqual((item["max"], item["opaque"]), (textures.MODEL_SIZE, True))
        self.assertTrue(item["png"].endswith("model-0.png"))


if __name__ == "__main__":
    unittest.main()
