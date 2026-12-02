"""The SOUNDS API (/api/create/sounds/..., app/soundsapi.py) through a running manager: listing, playing, exports,
replacing a stream with a WAV into "My Sounds", refusals that make no mod, putting the original back."""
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

from app import config, gamefiles, mods, server, sounds
from app.audio import xvag
from tests import audio_fixtures as fx
from tests.test_gamefiles import make_game
from tests.test_sounds import ARCH, BANK, CLAP, REACT, REACT9, game_files

HAS_NUMPY = find_spec("numpy") is not None
BUILD_STATE = {"exe": None, "built_from": None, "needed": {}, "up_to_date": False, "last_error": None}


class SoundsApiTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        root = Path(self._tmp.name)
        self.root = root
        self.game = make_game(root, game_files())
        (root / "mods").mkdir()
        web = root / "web"
        web.mkdir()
        (web / "index.html").write_text("<p>hi</p>", encoding="utf-8")
        self.settings = dataclasses.replace(config.Settings(), game=self.game, mods=root / "mods",
                                            state=root / "state", build_out=root / "build", setup=None,
                                            build_wt=root / "build-wt", profile_override=None,
                                            always_combined_exe=False)
        gamefiles.forget()
        sounds.forget()
        for p in (mock.patch("app.builder.state", return_value=BUILD_STATE),
                  mock.patch("app.procs.running_games", return_value=[]),
                  mock.patch("app.config.drive_candidates", return_value=[]),
                  mock.patch("app.textures.exports_root", return_value=root / "exports"),
                  mock.patch.object(sounds, "_tools_vgmstream", return_value=root / "none" / "vgmstream-cli.exe")):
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

    def upload(self, data):
        code, got = self.call("/api/create/upload", data=data, ctype="application/octet-stream")
        self.assertEqual(code, 200, got)
        return got["upload"]

    def wait(self, st):
        end = time.time() + 60
        while st["running"] and time.time() < end:
            time.sleep(0.05)
            code, st = self.call(f"/api/create/sounds/job?id={st['job']}")
            self.assertEqual(code, 200, st)
        return st

    def test_sound_routes_answer_json(self):
        code, cat = self.call("/api/create/sounds/catalog")
        self.assertEqual(code, 200, cat)
        self.assertEqual([g["id"] for g in cat["groups"]], ["banks", "reactions", "crowd", "other", "archives"])
        self.assertIn("vgmstream", cat["vgmstream"]["hint"])
        code, rows = self.call("/api/create/sounds/list?group=reactions&q=cheer")
        self.assertEqual([r["id"] for r in rows["rows"]], [REACT])
        code, arch = self.call(f"/api/create/sounds/archive?path={ARCH}.SKX&folder=Ump_A/Ball")
        self.assertEqual([r["name"] for r in arch["rows"]], ["BALL_01", "BALL_02"])
        code, info = self.call(f"/api/create/sounds/info?id={REACT}")
        self.assertEqual((code, info["kind"], info["saving"]["name"], info["saving"]["new"]),
                         (200, "stream", "My Sounds", True))
        code, info = self.call(f"/api/create/sounds/info?id={ARCH}.SKX%231")
        self.assertEqual((info["script"], info["can_replace"]), ("Strike!", False))
        code, err = self.call("/api/create/sounds/play", {"id": REACT9})
        self.assertEqual((code, err["error"]), (400, sounds.NEEDS_VGMSTREAM))
        code, err = self.call("/api/create/sounds/list?group=zzz")
        self.assertEqual(code, 400)
        code, err = self.call("/api/create/sounds/nothing")
        self.assertEqual(code, 404)
        self.assertFalse((self.root / "mods" / "My Sounds").exists())   # looking makes no mod

    @unittest.skipUnless(HAS_NUMPY, "numpy is not installed")
    def test_wav_404_until_made(self):
        code, _ = self.call(f"/api/create/sounds/wav?id={REACT}")
        self.assertEqual(code, 404)
        code, st = self.call("/api/create/sounds/play", {"id": REACT})
        self.assertEqual(code, 200, st)
        st = self.wait(st)
        self.assertIsNone(st["error"])
        code, raw = self.call(f"/api/create/sounds/wav?id={REACT}")
        self.assertEqual((code, raw[:4], raw[8:12]), (200, b"RIFF", b"WAVE"))
        code, out = self.call("/api/create/sounds/export", {"id": REACT, "what": "wav"})
        self.assertEqual(Path(out["saved_to"]).name, "CROWD_CHEER_01.wav")
        code, out = self.call("/api/create/sounds/export", {"id": f"{ARCH}.SKX#1", "what": "original"})
        self.assertEqual((code, Path(out["saved_to"]).name), (200, "STRIKE_01.xvag"))

    @unittest.skipUnless(HAS_NUMPY, "numpy is not installed")
    def test_replace_writes_romfs_part_in_my_sounds(self):
        up = self.upload(fx.wav(struct.pack("<h", 1200) * 4800, 1, 48000, 16))
        code, got = self.call("/api/create/sounds/replace", {"id": REACT, "upload": up})
        self.assertEqual(code, 200, got)
        self.assertEqual((got["mod"], got["new_mod"], got["mod_on"], got["saved"]), ("My Sounds", True, True,
                                                                                     f"romfs/{REACT}"))
        self.assertIn("1 channel made 4", got["note"])
        part = self.root / "mods" / "My Sounds" / "romfs" / REACT
        x = xvag.parse(part.read_bytes())
        self.assertEqual((x.channels, x.samples, x.codec), (4, 4800, fx.SADPCM))
        manifest = json.loads((self.root / "mods" / "My Sounds" / "mod.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest["workspace"], "Sounds")
        self.assertEqual((self.game / "game" / "romfs" / REACT).read_bytes(), game_files()[REACT])
        self.assertFalse(list((self.root / "state" / "cache" / "sounds").glob("replace-*")))
        code, info = self.call(f"/api/create/sounds/info?id={REACT}")
        self.assertTrue(info["in_mod"])
        code, st = self.call("/api/create/sounds/play", {"id": REACT, "mine": True})
        self.assertIsNone(self.wait(st)["error"])
        code, raw = self.call(f"/api/create/sounds/wav?id={REACT}&mine=1")
        self.assertEqual(code, 200)
        # a second replace goes into the same mod
        up = self.upload(fx.wav(bytes(400), 2, 22050, 16))
        code, got = self.call("/api/create/sounds/replace", {"id": REACT, "upload": up})
        self.assertEqual((code, got["new_mod"]), (200, False))

    def test_replace_refusals_make_no_mod(self):
        good = fx.wav(bytes(400), 1, 48000, 16)
        for sid, data in ((f"{ARCH}.SKX#1", good), (BANK, good), (REACT, b"ID3 not a wav"),
                          ("NSW/UI/A.TXT", good), (CLAP, good)):
            up = self.upload(data)
            code, got = self.call("/api/create/sounds/replace", {"id": sid, "upload": up})
            self.assertEqual(code, 400, got)
            self.assertTrue(got["error"])
            self.assertFalse((self.root / "state" / "uploads" / f"{up}.bin").exists())   # a refused upload is gone
        code, got = self.call("/api/create/sounds/replace", {"id": REACT, "upload": "0" * 32})
        self.assertEqual(code, 400)
        self.assertEqual(sorted(p.name for p in (self.root / "mods").iterdir()), [])
        with mock.patch.object(self.app, "_busy", return_value=(409, {"error": "Play is running."})):
            up = self.upload(good)
            code, got = self.call("/api/create/sounds/replace", {"id": REACT, "upload": up})
            self.assertEqual((code, got["error"]), (409, "Play is running."))

    @unittest.skipUnless(HAS_NUMPY, "numpy is not installed")
    def test_bank_routes(self):
        code, got = self.call(f"/api/create/sounds/bank?id={BANK}")
        self.assertEqual(code, 200, got)
        self.assertEqual(got["sounds"][1]["name"], "Bat Crack Hard_01.wav")
        up = self.upload(fx.wav(struct.pack("<h", 1200) * 4800, 1, 48000, 16))
        code, got = self.call("/api/create/sounds/bank-replace", {"id": BANK, "sound": "Bat Crack Hard_01", "upload": up})
        self.assertEqual(code, 200, got)
        self.assertEqual((got["mod"], got["new_mod"], got["mod_on"], got["saved"]),
                         ("My Sounds", True, True, f"sounds/{BANK}/Bat Crack Hard_01.wav"))
        part = self.root / "mods" / "My Sounds" / "sounds" / BANK / "Bat Crack Hard_01.wav"
        self.assertEqual(sounds.wav.read_header(part).channels, 2)
        self.assertFalse((self.root / "state" / "uploads" / f"{up}.bin").exists())
        mod = next(m for m in mods.load_all(self.settings) if m.id == "My Sounds")
        self.assertEqual(mod.sounds, self.root / "mods" / "My Sounds" / "sounds")
        code, got = self.call(f"/api/create/sounds/bank?id={BANK}")
        mine = {r["name"]: r["mine"] for r in got["sounds"]}
        self.assertEqual(mine["Bat Crack Hard_01.wav"], "Bat Crack Hard_01.wav")
        self.assertIsNone(mine["Bat1_v3_07.wav"])
        up = self.upload(fx.wav(struct.pack("<h", 1200) * 480, 1, 48000, 16))   # the screen sends "#<index>"
        code, got = self.call("/api/create/sounds/bank-replace", {"id": BANK, "sound": "#0", "upload": up})
        self.assertEqual((code, got["saved"]), (200, f"sounds/{BANK}/#0.wav"))
        code, got = self.call(f"/api/create/sounds/bank?id={BANK}")
        self.assertEqual(got["sounds"][0]["mine"], "#0.wav")
        # refused: no change, upload gone
        up = self.upload(fx.wav(bytes(400), 1, 48000, 16))
        code, got = self.call("/api/create/sounds/bank-replace", {"id": BANK, "sound": "Shower", "upload": up})
        self.assertEqual(code, 400, got)
        self.assertIn("repeats in the game", got["error"])
        self.assertFalse((self.root / "state" / "uploads" / f"{up}.bin").exists())
        code, got = self.call("/api/create/sounds/bank-put-back", {"id": BANK, "sound": "Bat Crack Hard_01"})
        self.assertEqual((code, got["removed"], got["mod"]), (200, True, "My Sounds"))
        self.assertFalse(part.exists())

    def test_bank_replace_refused_makes_no_mod(self):
        up = self.upload(fx.wav(bytes(400), 1, 48000, 16))
        code, got = self.call("/api/create/sounds/bank-replace", {"id": REACT, "sound": "x", "upload": up})
        self.assertEqual(code, 400, got)
        self.assertEqual(list((self.root / "mods").iterdir()), [])

    def test_put_back_removes_part(self):
        folder = self.root / "mods" / "Mine"
        (folder / "romfs" / REACT).parent.mkdir(parents=True)
        (folder / "romfs" / REACT).write_bytes(b"x")
        (folder / "mod.json").write_text(json.dumps({"name": "Mine", "workspace": "sounds"}), encoding="utf-8")
        code, got = self.call("/api/create/sounds/put-back", {"id": REACT})
        self.assertEqual((code, got["removed"], got["mod"]), (200, True, "Mine"))
        self.assertFalse((folder / "romfs" / "NSW").exists())
        code, got = self.call("/api/create/sounds/put-back", {"id": REACT})
        self.assertEqual(got["removed"], False)


if __name__ == "__main__":
    unittest.main()
