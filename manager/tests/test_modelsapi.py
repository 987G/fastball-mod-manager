"""The 3D MODELS API (/api/create/models/..., app/modelsapi.py) through a running manager: listing, the viewer's data,
exports, edits into "My Models" (both files), refusals that make no mod, putting the original back, Bat Shapes."""
import dataclasses
import json
import struct
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from importlib.util import find_spec
from pathlib import Path
from unittest import mock

from app import config, gamefiles, models3d, server
from app.models import modl
from tests import model_fixtures as fx
from tests.test_gamefiles import make_game
from tests.test_models3d import BALL, BAT, SHOE, game_files

HAS_NUMPY = find_spec("numpy") is not None
BUILD_STATE = {"exe": None, "built_from": None, "needed": {}, "up_to_date": False, "last_error": None}
TRI_OBJ = b"v 0 0 0\nv 1 0 0\nv 0 1 0\nvt 0 0\nvt 1 0\nvt 0 1\nf 1/1 2/2 3/3\n"


class ModelsApiTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        root = Path(self._tmp.name)
        self.root = root
        self.files = game_files()
        self.game = make_game(root, self.files)
        (root / "mods").mkdir()
        web = root / "web"
        web.mkdir()
        (web / "index.html").write_text("<p>hi</p>", encoding="utf-8")
        self.settings = dataclasses.replace(config.Settings(), game=self.game, mods=root / "mods",
                                            state=root / "state", build_out=root / "build", setup=None,
                                            build_wt=root / "build-wt", profile_override=None,
                                            always_combined_exe=False)
        gamefiles.forget()
        models3d.forget()
        for p in (mock.patch("app.builder.state", return_value=BUILD_STATE),
                  mock.patch("app.procs.running_games", return_value=[]),
                  mock.patch("app.config.drive_candidates", return_value=[]),
                  mock.patch("app.textures.exports_root", return_value=root / "exports")):
            p.start()
            self.addCleanup(p.stop)
        self.app = server.App(self.settings, root / "state" / "settings.json", web=web)
        self.httpd = server.make_server(self.app, 0)
        self.base = f"http://127.0.0.1:{self.httpd.server_address[1]}"
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        self.addCleanup(self.httpd.server_close)
        self.addCleanup(self.httpd.shutdown)
        self.mine = root / "mods" / "My Models" / "romfs"

    def call(self, path, body=None, data=None, ctype=None):
        headers = {}
        if body is not None:
            data, ctype = json.dumps(body).encode(), "application/json"
        if ctype:
            headers["Content-Type"] = ctype
        req = urllib.request.Request(self.base + path, data=data, headers=headers,
                                     method="GET" if data is None else "POST")
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                raw, code, kind = r.read(), r.status, r.headers.get("Content-Type", "")
        except urllib.error.HTTPError as err:
            raw, code, kind = err.read(), err.code, err.headers.get("Content-Type", "")
            err.close()
        return code, (json.loads(raw) if kind.startswith("application/json") else raw)

    def upload(self, data):
        code, got = self.call("/api/create/upload", data=data, ctype="application/octet-stream")
        self.assertEqual(code, 200, got)
        return got["upload"]

    def wait(self, st):
        end = time.time() + 120
        while st["running"] and time.time() < end:
            time.sleep(0.05)
            code, st = self.call(f"/api/create/models/job?id={st['job']}")
            self.assertEqual(code, 200, st)
        return st

    def test_model_routes_answer(self):
        code, cat = self.call("/api/create/models/catalog")
        self.assertEqual(code, 200, cat)
        self.assertEqual([g["id"] for g in cat["groups"]], ["bats", "balls", "gear", "bodies", "props", "other"])
        code, rows = self.call("/api/create/models/list?group=balls")
        self.assertEqual([r["path"] for r in rows["models"]], [BALL])
        code, info = self.call(f"/api/create/models/info?path={BAT}")
        self.assertEqual((code, info["bat"], info["saving"]["name"], info["saving"]["new"]),
                         (200, True, "My Models", True))
        code, blob = self.call(f"/api/create/models/geometry?path={BALL}")
        self.assertEqual((code, blob[:4]), (200, b"MDL1"))
        code, shapes = self.call("/api/create/models/bat-shapes")
        self.assertIn("wiffle", [p["id"] for p in shapes["presets"]])
        code, err = self.call("/api/create/models/info?path=NSW/OBJECTS/G4BATTEXTURES.TEX")
        self.assertEqual(code, 400)
        code, err = self.call("/api/create/models/nothing")
        self.assertEqual(code, 404)
        self.assertFalse((self.root / "mods" / "My Models").exists())     # looking makes no mod

    def test_replace_writes_both_files_in_my_models(self):
        up = self.upload(TRI_OBJ)
        code, got = self.call("/api/create/models/replace", {"path": BALL, "mesh": 0, "upload": up, "fit": True})
        self.assertEqual(code, 200, got)
        self.assertEqual((got["mod"], got["new_mod"], got["mod_on"]), ("My Models", True, True))
        self.assertEqual(got["saved"], [f"romfs/{BALL}", f"romfs/{BALL[:-4]}.0.MOD"])
        m = modl.Model((self.mine / BALL).read_bytes(), (self.mine / (BALL[:-4] + ".0.MOD")).read_bytes())
        self.assertEqual(m.meshes[0].vertices, 3)
        manifest = json.loads((self.root / "mods" / "My Models" / "mod.json").read_text(encoding="utf-8"))
        self.assertEqual((manifest["name"], manifest["workspace"]), ("My Models", "Other"))
        self.assertEqual((self.game / "game" / "romfs" / BALL).read_bytes(), self.files[BALL])
        self.assertFalse(list((self.root / "state" / "uploads").glob("*.bin")))
        code, info = self.call(f"/api/create/models/info?path={BALL}")
        self.assertTrue(info["in_mod"])
        self.assertEqual(info["meshes"][0]["vertices"], 3)
        code, blob = self.call(f"/api/create/models/geometry?path={BALL}&mine=1")
        head = json.loads(blob[8:8 + struct.unpack_from("<I", blob, 4)[0]])
        self.assertEqual(head["meshes"][0]["vertices"], 3)
        code, blob = self.call(f"/api/create/models/geometry?path={BALL}")
        head = json.loads(blob[8:8 + struct.unpack_from("<I", blob, 4)[0]])
        self.assertEqual(head["meshes"][0]["vertices"], 24)
        # then hide and scale on the mod's copy, and revert the mesh: the game's model again, the copy goes
        for body in ({"path": BALL, "mesh": 0}, ):
            code, got = self.call("/api/create/models/hide", body)
            self.assertEqual((code, got["new_mod"]), (200, False), got)
        code, got = self.call("/api/create/models/revert", {"path": BALL, "mesh": 0})
        self.assertEqual((code, got["same_as_game"], got["removed"]), (200, True, True), got)
        self.assertFalse((self.mine / BALL).exists())

    def test_refusals_make_no_mod(self):
        up = self.upload(b"v 0 0 0\n")
        for path, body in (("replace", {"path": BALL, "mesh": 0, "upload": up}),
                           ("replace", {"path": SHOE, "mesh": 0, "upload": self.upload(TRI_OBJ)}),
                           ("hide", {"path": SHOE, "mesh": 0}),
                           ("scale", {"path": BALL, "mesh": 0, "x": 0, "y": 1, "z": 1}),
                           ("hide", {"path": BALL, "mesh": 3}),
                           ("bat-shape", {"preset": "club", "thickness": 9})):
            code, got = self.call(f"/api/create/models/{path}", body)
            self.assertEqual(code, 400, (path, got))
            self.assertTrue(got["error"].endswith("."), got)
        self.assertFalse((self.root / "mods" / "My Models").exists())
        self.assertFalse(list((self.root / "state" / "uploads").glob("*.bin")))

    def test_put_back_removes_both(self):
        code, got = self.call("/api/create/models/scale", {"path": BALL, "mesh": 0, "x": 2, "y": 2, "z": 2})
        self.assertEqual(code, 200, got)
        self.assertTrue((self.mine / (BALL[:-4] + ".0.MOD")).is_file())
        code, got = self.call("/api/create/models/put-back", {"path": BALL})
        self.assertEqual((code, got["removed"], got["mod"]), (200, True, "My Models"))
        self.assertFalse((self.mine / BALL).exists() or (self.mine / (BALL[:-4] + ".0.MOD")).exists())
        code, got = self.call("/api/create/models/put-back", {"path": BALL})
        self.assertEqual((code, got["removed"]), (200, False))

    def test_bat_shape_writes_the_bat(self):
        code, got = self.call("/api/create/models/bat-shape", {"preset": "wiffle", "thickness": 1.0})
        self.assertEqual(code, 200, got)
        self.assertEqual(got["saved"], [f"romfs/{BAT}", f"romfs/{BAT[:-4]}.0.MOD"])
        m = modl.Model((self.mine / BAT).read_bytes(), (self.mine / (BAT[:-4] + ".0.MOD")).read_bytes())
        game = modl.Model(*fx.model([fx.bat("bat"), fx.bat("bat_Torpedo", z1=1.5)], "bat"))
        self.assertLess(m.meshes[0].bounds[3], game.meshes[0].bounds[3] * 0.6)
        # "normal" at thickness 1 is the game's bat: the copy goes
        code, got = self.call("/api/create/models/bat-shape", {"preset": "normal", "thickness": 1.0})
        self.assertEqual(code, 200, got)
        self.assertFalse((self.mine / BAT).exists())

    def test_export_job_writes_obj_mtl_png(self):
        code, st = self.call("/api/create/models/export", {"path": BALL, "mesh": None})
        self.assertEqual(code, 200, st)
        st = self.wait(st)
        self.assertIsNone(st["error"])
        folder = Path(st["folder"])
        self.assertEqual(folder.parent, self.root / "exports" / "Models")
        text = (folder / "BALL.obj").read_text(encoding="utf-8")
        self.assertIn("mtllib BALL.mtl", text)
        self.assertEqual(sum(1 for ln in text.splitlines() if ln.startswith("f ")), 12)
        mtl = (folder / "BALL.mtl").read_text(encoding="utf-8")
        if HAS_NUMPY:
            self.assertIn("map_Kd ball-color.png", mtl)
            self.assertEqual((folder / "ball-color.png").read_bytes()[:8], b"\x89PNG\r\n\x1a\n")
        code, st = self.call("/api/create/models/export", {"path": BAT, "mesh": 1})
        st = self.wait(st)
        self.assertTrue(Path(st["saved_to"]).name.startswith("G4GAMEBAT_bat_Torpedo"))
        code, err = self.call("/api/create/models/export", {"path": BAT, "mesh": 7})
        self.assertEqual(code, 400)


if __name__ == "__main__":
    unittest.main()
