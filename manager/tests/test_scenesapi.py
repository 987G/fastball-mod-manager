"""3D STADIUMS and ON A PLAYER API (/api/create/stadiums/..., /api/create/player/..., app/scenesapi.py) through a
running manager: parks, a park's parts, the viewer's data job and blob, picture runs, the mannequin; S2's replace goes
through the TEXTURES route and a texture it can't write is refused without making a mod."""
import dataclasses
import json
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest import mock

from app import config, gamefiles, server, stadium3d
from app.models import modl
from app.tex import png
from tests import test_player3d, test_stadium3d
from tests.test_gamefiles import make_game

BUILD_STATE = {"exe": None, "built_from": None, "needed": {}, "up_to_date": False, "last_error": None}
SIGNS = "NSW/STADIUMS/NYY/TEXTURES_COLOR.TEX"


class ScenesApiTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        root = self.root = Path(self._tmp.name)
        files = test_stadium3d.scene_files()
        files.update(test_player3d.files())
        self.game = make_game(root, files)
        (root / "mods").mkdir()
        web = root / "web"
        web.mkdir()
        (web / "index.html").write_text("<p>hi</p>", encoding="utf-8")
        self.settings = dataclasses.replace(config.Settings(), game=self.game, mods=root / "mods",
                                            state=root / "state", build_out=root / "build", setup=None,
                                            build_wt=root / "build-wt", profile_override=None,
                                            always_combined_exe=False)
        gamefiles.forget()
        stadium3d.forget()
        for p in (mock.patch("app.builder.state", return_value=BUILD_STATE),
                  mock.patch("app.procs.running_games", return_value=[]),
                  mock.patch("app.config.drive_candidates", return_value=[])):
            p.start()
            self.addCleanup(p.stop)
        self.app = server.App(self.settings, root / "state" / "settings.json", web=web)
        self.httpd = server.make_server(self.app, 0)
        self.base = f"http://127.0.0.1:{self.httpd.server_address[1]}"
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        self.addCleanup(self.httpd.server_close)
        self.addCleanup(self.httpd.shutdown)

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

    def test_routes_answer(self):
        code, got = self.call("/api/create/stadiums/parks")
        self.assertEqual((code, [p["id"] for p in got["parks"]]), (200, ["CIN", "NYY"]))
        code, info = self.call("/api/create/stadiums/info?park=NYY")
        self.assertEqual((code, info["roof"], info["saving"]["name"]), (200, True, "My Stadiums"))
        code, raw = self.call("/api/create/stadiums/blob?park=NYY")
        self.assertEqual(code, 404)
        code, st = self.call("/api/create/stadiums/build", {"park": "NYY"})
        self.assertEqual(code, 200, st)
        end = time.time() + 30
        while not st.get("ready") and st.get("running") and time.time() < end:
            time.sleep(0.05)
            code, st = self.call(f"/api/create/stadiums/job?id={st['job']}")
        code, raw = self.call("/api/create/stadiums/blob?park=NYY")
        self.assertEqual((code, raw[:4]), (200, b"MDL1"))
        code, again = self.call("/api/create/stadiums/build", {"park": "NYY"})
        self.assertEqual(again, {"ready": True})
        code, missing = self.call("/api/create/stadiums/info?park=XYZ")
        self.assertEqual(code, 404)
        code, raw = self.call("/api/create/player/geometry")
        self.assertEqual((code, raw[:4]), (200, b"MDL1"))
        code, u = self.call(f"/api/create/player/uniform?slot={test_player3d.HOME}&letters={test_player3d.NYY}")
        self.assertEqual((code, u["letters"]), (200, test_player3d.NYY))
        self.assertFalse((self.root / "mods" / "My Stadiums").exists())         # looking makes no mod

    def test_texture_runs_one_per_pack(self):
        seen = []

        def many(pics, settings, rel, indices):
            seen.append((rel, indices))
            return {"job": f"scene:{rel}", "running": False, "done": 1, "total": 1, "ready": indices, "failed": {},
                    "error": None, "folder": None}
        with mock.patch("app.textures.Pictures.many", many):
            code, got = self.call("/api/create/stadiums/textures", {"park": "NYY"})
        self.assertEqual(code, 200, got)
        self.assertEqual(sorted(seen), [("NSW/STADIUMS/COMMON/GRASS.TEX", [0]), (SIGNS, [0, 1])])
        self.assertEqual([r["pack"] for r in got["runs"]], ["NSW/STADIUMS/COMMON/GRASS.TEX", SIGNS])

    def _png(self, w=8, h=8):
        path = self.root / "p.png"
        png.write(path, w, h, bytes([16, 32, 48, 255]) * (w * h))
        code, up = self.call("/api/create/upload", data=path.read_bytes(), ctype="application/octet-stream")
        return up["upload"]

    def test_replace_keeps_showing_and_glow_follows(self):
        glow = "PHRoofClosed (1)-color"     # standing in for the part's _Emissive texture (a BC1 one: writable)
        with mock.patch.object(stadium3d, "emissive_of", lambda model, i: glow if i == 0 else None):
            code, got = self.call("/api/create/stadiums/replace", {"park": "NYY", "part": 0, "upload": self._png()})
            self.assertEqual(code, 200, got)
            self.assertEqual((got["mod"], got["glow"]), ("My Stadiums", "replaced"))
            mine = self.root / "mods" / "My Stadiums" / "textures"
            self.assertEqual([p.name for p in (mine / SIGNS).iterdir()], ["phshell (1)-color.png"])
            self.assertEqual([p.name for p in (mine / "NSW/STADIUMS/COMMON/GRASS.TEX").iterdir()],
                             ["phroofclosed (1)-color.png"])
            code, info = self.call("/api/create/stadiums/info?park=NYY")      # opened again: still the mod's picture
            self.assertTrue(info["textures"]["PHshell (1)-color"]["mine"])
            self.assertEqual(info["parts"][0]["emissive"], glow)
        code, raw = self.call(f"/api/create/stadiums/mine?pack={SIGNS}&name=PHshell%20(1)-color")
        self.assertEqual((code, raw[1:4]), (200, b"PNG"))
        code, none = self.call(f"/api/create/stadiums/mine?pack={SIGNS}&name=PHdither%20(2)-color")
        self.assertEqual(code, 404)

    def test_replace_glow_in_a_format_not_written_keeps_colour_only(self):
        with mock.patch.object(stadium3d, "emissive_of", lambda model, i: "PHdither (2)-color" if i == 0 else None):
            code, got = self.call("/api/create/stadiums/replace", {"park": "NYY", "part": 0, "upload": self._png()})
        self.assertEqual((code, got["glow"]), (200, "cant"))
        folder = self.root / "mods" / "My Stadiums" / "textures" / SIGNS
        self.assertEqual([p.name for p in folder.iterdir()], ["phshell (1)-color.png"])

    def test_replace_unwritable_refused_no_mod(self):
        path = self.root / "p.png"
        png.write(path, 12, 12, b"\x10\x20\x30\xff" * 144)
        code, up = self.call("/api/create/upload", data=path.read_bytes(), ctype="application/octet-stream")
        code, got = self.call("/api/create/tex/replace", {"path": SIGNS, "name": "PHdither (2)-color",
                                                          "upload": up["upload"]})
        self.assertEqual(code, 400)
        self.assertIn("can't write", got["error"])
        self.assertFalse((self.root / "mods" / "My Stadiums").exists())
        code, up = self.call("/api/create/upload", data=path.read_bytes(), ctype="application/octet-stream")
        code, got = self.call("/api/create/tex/replace", {"path": SIGNS, "name": "PHshell (1)-color",
                                                          "upload": up["upload"]})
        self.assertEqual((code, got["mod"]), (200, "My Stadiums"))


if __name__ == "__main__":
    unittest.main()
