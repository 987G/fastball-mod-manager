"""The GAME FILES / TEXTURES API (/api/create/..., app/createapi.py) through a running manager: uploads, replacing a
texture and a whole file into the Saving-to mod, refusals, and pictures served only once drawn."""
import dataclasses
import importlib.util
import json
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest import mock

from app import config, gamefiles, launcher, server, textures
from app.tex import exr, png
from tests.test_gamefiles import make_game
from tests.test_textures_screen import UNIFORM, UNIFORM_SPECS, pack_bytes
from tests.test_uniforms import RULES, UNIS, game_bytes

HAVE_NUMPY = importlib.util.find_spec("numpy") is not None
BUILD_STATE = {"exe": None, "built_from": None, "needed": {}, "up_to_date": False, "last_error": None}


class CreateApiTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        root = Path(self._tmp.name)
        self.root = root
        self.game = make_game(root, {UNIFORM: pack_bytes(UNIFORM_SPECS), "NSW/UI/A.TXT": b"hello",
                                     "FRONTEND/UNIFORMS/MLBUNIRULES.JSON": game_bytes(RULES),
                                     "FRONTEND/UNIFORMS/MLBUNIS.JSON": game_bytes(UNIS),
                                     "CROSS/LIVE/X.WEBP": b"RIFF0000WEBP", "NSW/TOOLS/RUN.BAT": b"@echo x",
                                     "NSW/TOOLS/SAVER.SCR": b"MZ program", "NSW/TOOLS/X.EXE": b"MZ",
                                     "NSW/UI/B.SCR": b"script text"})
        (root / "mods").mkdir()
        (root / "secret.txt").write_text("secret", encoding="utf-8")
        web = root / "web"
        web.mkdir()
        (web / "index.html").write_text("<p>hi</p>", encoding="utf-8")
        self.settings = dataclasses.replace(config.Settings(), game=self.game, mods=root / "mods",
                                            state=root / "state", build_out=root / "build",
                                            build_wt=root / "build-wt", profile_override=None,
                                            always_combined_exe=False)
        gamefiles.forget()
        self.popen = mock.patch("subprocess.Popen").start()
        self.addCleanup(mock.patch.stopall)
        for p in (mock.patch("app.builder.state", return_value=BUILD_STATE),
                  mock.patch("app.procs.running_games", return_value=[]),
                  mock.patch("app.config.drive_candidates", return_value=[]),
                  mock.patch.object(textures, "exports_root", return_value=root / "exports"),
                  mock.patch("os.startfile", create=True)):
            self.started = p.start()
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
            with urllib.request.urlopen(req, timeout=20) as r:
                raw, code, kind = r.read(), r.status, r.headers.get("Content-Type", "")
        except urllib.error.HTTPError as err:
            raw, code, kind = err.read(), err.code, err.headers.get("Content-Type", "")
            err.close()
        return code, (json.loads(raw) if kind.startswith("application/json") else raw)

    def upload(self, data):
        code, got = self.call("/api/create/upload", data=data, ctype="application/octet-stream")
        self.assertEqual(code, 200, got)
        return got["upload"]

    def png_bytes(self, w, h):
        path = self.root / "p.png"
        png.write(path, w, h, b"\x10\x20\x30\xff" * (w * h))
        return path.read_bytes()

    def test_routes_answer_json(self):
        code, top = self.call("/api/create/files?folder=")
        self.assertEqual(code, 200)
        self.assertIn("NSW", [d["name"] for d in top["dirs"]])
        code, found = self.call("/api/create/files/search?q=uniform.tex")
        self.assertEqual([r["path"] for r in found["results"]], [UNIFORM])
        code, text = self.call("/api/create/files/text?path=NSW/UI/A.TXT")
        self.assertEqual(text["text"], "hello")
        code, raw = self.call("/api/create/files/raw?path=CROSS/LIVE/X.WEBP")
        self.assertEqual((code, raw), (200, b"RIFF0000WEBP"))
        code, cat = self.call("/api/create/tex/catalog?kind=uniforms")
        self.assertEqual(cat["groups"][0]["teams"][0]["name"], "NYY")
        code, got = self.call(f"/api/create/tex/pack?path={UNIFORM}")
        self.assertEqual((code, got["kind"], got["saving"]["name"], got["saving"]["new"]),
                         (200, "uniforms", "My Uniforms", True))
        code, sv = self.call("/api/create/saving?kind=menus")
        self.assertEqual((sv["mode"], sv["target"]["name"]), ("auto", "My Menus"))
        code, unis = self.call("/api/create/uniforms")
        self.assertEqual(unis["teams"], {"0": "BAL", "7": "NYY"})
        self.assertFalse((self.root / "mods" / "My Uniforms").exists())   # looking makes no mod

    def test_upload_then_replace_texture(self):
        up = self.upload(self.png_bytes(32, 16))
        code, got = self.call("/api/create/tex/replace", {"path": UNIFORM, "name": "jersey-color", "upload": up})
        self.assertEqual(code, 200, got)
        self.assertEqual((got["mod"], got["note"]), ("My Uniforms", "2x larger"))
        pic = self.root / "mods" / "My Uniforms" / "textures" / UNIFORM / "jersey-color.png"
        self.assertTrue(pic.is_file())
        manifest = json.loads((self.root / "mods" / "My Uniforms" / "mod.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest["workspace"], "Uniforms")
        code, raw = self.call(f"/api/create/tex/mine?path={UNIFORM}&name=jersey-color")
        self.assertEqual(raw, pic.read_bytes())
        code, got = self.call(f"/api/create/tex/pack?path={UNIFORM}")
        self.assertTrue(got["entries"][0]["in_mod"])
        self.assertFalse(got["saving"]["new"])
        code, back = self.call("/api/create/tex/put-back", {"path": UNIFORM, "name": "jersey-color"})
        self.assertEqual((code, back["removed"]), (200, True))
        self.assertFalse(pic.exists())
        # the upload is used once
        code, again = self.call("/api/create/tex/replace", {"path": UNIFORM, "name": "jersey-color", "upload": up})
        self.assertEqual(code, 400)

    @unittest.skipUnless(HAVE_NUMPY, "making an EXR needs numpy")
    def test_lighting_layer_by_exr(self):
        from tests import test_tex_light as lit
        path = self.game / "game" / "romfs" / lit.MAPS
        raw = lit.maps_pack(path)
        with (self.game / "game" / "romfs_list.tsv").open("ab") as f:
            f.write(f"{len(raw)}\t0\t/{lit.MAPS}\r\n".encode())
        gamefiles.forget()
        exr.write(self.root / "x.exr", lit.light(32, 16))
        data = (self.root / "x.exr").read_bytes()
        ask = {"path": lit.MAPS, "name": "atlas_0_a"}
        code, got = self.call("/api/create/tex/replace", {**ask, "layer": 2, "upload": self.upload(self.png_bytes(32, 16))})
        self.assertEqual((code, got["error"]), (400, textures.TAKES_EXR))
        self.assertFalse((self.root / "mods" / "My Stadiums").exists())
        code, got = self.call("/api/create/tex/replace", {**ask, "layer": 2, "upload": self.upload(data)})
        self.assertEqual((code, got["saved"]), (200, f"textures/{lit.MAPS}/atlas_0_a__layer2.exr"), got)
        code, got = self.call(f"/api/create/tex/pack?path={lit.MAPS}")
        self.assertEqual(got["entries"][0]["layers_in_mod"], [2])
        code, got = self.call("/api/create/tex/picture", {**ask, "index": 0, "kind": "mine1"})
        self.assertEqual((code, got["error"]), (404, "Your mod has no picture for this layer."))
        code, got = self.call("/api/create/tex/picture", {**ask, "index": 0, "kind": "mine2"})
        self.assertEqual((code, got["total"]), (200, 1))
        code, back = self.call("/api/create/tex/put-back", {**ask, "layer": 1})
        self.assertEqual((code, back["removed"]), (200, False))
        code, back = self.call("/api/create/tex/put-back", {**ask, "layer": 2})
        self.assertEqual((code, back["removed"]), (200, True))

    def test_replace_whole_file_and_edit_copy(self):
        up = self.upload(b"new text")
        code, got = self.call("/api/create/files/replace", {"path": "nsw/ui/a.txt", "upload": up})
        self.assertEqual((code, got["mod"], got["saved"]), (200, "My Game Files", "romfs/NSW/UI/A.TXT"))
        self.assertEqual((self.root / "mods" / "My Game Files" / "romfs" / "NSW/UI/A.TXT").read_bytes(), b"new text")
        code, got = self.call("/api/create/files/edit-copy", {"path": "NSW/UI/A.TXT"})
        self.assertEqual(code, 200)
        copy = self.root / "mods" / "My Game Files" / "romfs" / "NSW/UI/A.TXT"
        self.assertTrue(copy.is_file())
        argv = self.popen.call_args[0][0]
        self.assertTrue(argv[0].lower().endswith("notepad.exe"))
        self.assertEqual(argv[1], str(copy))
        self.started.assert_not_called()
        code, info = self.call("/api/create/files/info?path=NSW/UI/A.TXT")
        self.assertTrue(info["in_mod"])
        self.assertEqual(info["editable"], "text")
        code, got = self.call("/api/create/files/put-back", {"path": "NSW/UI/A.TXT"})
        self.assertEqual((code, got["removed"]), (200, True))
        code, got = self.call("/api/create/files/export", {"path": "NSW/UI/A.TXT"})
        self.assertEqual(Path(got["saved_to"]).read_bytes(), b"hello")

    def test_edit_copy_never_runs_a_program(self):
        for rel in ("NSW/TOOLS/RUN.BAT", "NSW/TOOLS/X.EXE", "CROSS/LIVE/X.WEBP"):
            code, got = self.call("/api/create/files/edit-copy", {"path": rel})
            self.assertEqual(code, 400, rel)
            self.assertIn("can't", got["error"])
            code, info = self.call("/api/create/files/info?path=" + rel)
            self.assertIsNone(info["editable"])
        self.started.assert_not_called()
        self.popen.assert_not_called()
        self.assertEqual(list((self.root / "mods").iterdir()), [])   # nothing copied, no mod made
        # a .SCR is a screensaver to Windows: opened as text in Notepad, never run
        code, got = self.call("/api/create/files/edit-copy", {"path": "NSW/TOOLS/SAVER.SCR"})
        self.assertEqual(code, 200)
        argv = self.popen.call_args[0][0]
        self.assertTrue(argv[0].lower().endswith("notepad.exe"))
        self.assertTrue(argv[1].endswith("SAVER.SCR"))
        self.started.assert_not_called()

    def test_new_my_mod_goes_to_the_bottom_of_the_library(self):
        from app import library, mods
        z = self.root / "mods" / "Zzz"
        z.mkdir()
        (z / "mod.json").write_text('{"name": "Zzz"}', encoding="utf-8")
        library.move(mods.load_all(self.settings), self.settings, "Zzz", "bottom")
        up = self.upload(self.png_bytes(16, 8))
        code, got = self.call("/api/create/tex/replace", {"path": UNIFORM, "name": "jersey-color", "upload": up})
        self.assertEqual(code, 200, got)
        order = [m.id for m in library.ordered(mods.load_all(self.settings), self.settings)]
        self.assertEqual(order[-1], "My Uniforms")
        self.assertTrue(got["mod_on"])

    def test_failed_write_removes_a_just_made_mod(self):
        up = self.upload(self.png_bytes(16, 8))
        with mock.patch.object(textures, "replace", side_effect=OSError("disk full")):
            code, got = self.call("/api/create/tex/replace", {"path": UNIFORM, "name": "jersey-color",
                                                              "upload": up})
        self.assertEqual(code, 500)
        self.assertFalse((self.root / "mods" / "My Uniforms").exists())

    def test_uniform_editors_save_into_my_uniforms(self):
        rules = self.call("/api/create/uniforms")[1]["rules"]
        rules[0]["percentage"] = 40
        code, got = self.call("/api/create/uniforms/rules", {"rules": rules})
        self.assertEqual((code, got["mod"], got["kept"]), (200, "My Uniforms", True))
        code, got = self.call("/api/create/uniforms/list", {"changes": [{"id": 9, "hideInFE": 0}]})
        self.assertEqual(code, 200)
        code, unis = self.call("/api/create/uniforms")
        self.assertEqual(unis["from_mod"], {"rules": True, "list": True})
        code, got = self.call("/api/create/uniforms/default", {"which": "rules"})
        self.assertEqual((code, got["removed"]), (200, True))
        code, bad = self.call("/api/create/uniforms/rules", {"rules": [dict(rules[0], percentage=500)]})
        self.assertEqual(code, 400)
        self.assertIn("percentage", bad["error"])

    def test_create_routes_refuse_paths_outside(self):
        for path in ("/api/create/files/raw?path=../../secret.txt", "/api/create/files/raw?path=C:/x",
                     "/api/create/files/text?path=NSW/../../secret.txt", "/api/create/tex/pack?path=../x.TEX",
                     "/api/create/tex/picture?path=../x.TEX&i=0&kind=thumb"):
            code, got = self.call(path)
            self.assertIn(code, (400, 404), path)
            self.assertIsInstance(got, dict)
        up = self.upload(b"x")
        code, got = self.call("/api/create/files/replace", {"path": "../secret.txt", "upload": up})
        self.assertEqual(code, 400)
        code, got = self.call("/api/create/files/replace", {"path": "NSW/UI/A.TXT", "upload": "../../secret"})
        self.assertEqual(code, 400)
        code, got = self.call("/api/create/open", {"what": "C:/Windows"})
        self.assertEqual(code, 400)
        self.assertEqual(sorted(p.name for p in (self.root / "mods").iterdir()), [])

    def test_upload_needs_octet_stream(self):
        code, got = self.call("/api/create/upload", data=b"x", ctype="application/json")
        self.assertEqual(code, 415)
        code, got = self.call("/api/create/upload", data=b"x", ctype="text/plain")
        self.assertEqual(code, 415)

    def test_busy_refuses_writes(self):
        up = self.upload(self.png_bytes(16, 8))
        with mock.patch.object(self.app.session, "status", "building"):
            code, got = self.call("/api/create/tex/replace", {"path": UNIFORM, "name": "jersey-color",
                                                              "upload": up})
        self.assertEqual(code, 409)
        self.assertFalse((self.root / "mods" / "My Uniforms").exists())

    def test_picture_404_until_ready(self):
        code, got = self.call(f"/api/create/tex/picture?path={UNIFORM}&i=0&kind=thumb")
        self.assertEqual(code, 404)
        code, got = self.call(f"/api/create/tex/picture?path={UNIFORM}&i=x&kind=thumb")
        self.assertEqual(code, 400)


if __name__ == "__main__":
    unittest.main()
