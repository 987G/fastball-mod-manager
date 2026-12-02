"""The ROSTERS screen's API (/api/rosters/...) through the manager's own HTTP server, on a made-up league in a fake
game folder; no game data."""
import base64
import http.client
import json
import threading
import urllib.error
import urllib.request
from unittest import mock

from app import launcher, rostereditor as ed, rosters, server
from tests.test_rosterpics import FACE, PNG, small_pack
from tests.le90_fixtures import APP_SIZES, league_bytes
from tests.test_roster_whole_mods import club_players
from tests.test_rostereditor import Fixture, recipe

BUILD_STATE = {"exe": None, "built_from": None, "needed": {}, "up_to_date": False, "last_error": None}


class Api(Fixture):
    def setUp(self):
        super().setUp()
        small_pack(self.romfs / FACE, "ruth_babe-color")
        with self.tsv.open("ab") as f:
            f.write(f"{(self.romfs / FACE).stat().st_size}\t0\t/{FACE}\r\n".encode())
        for p in (mock.patch("app.builder.state", return_value=BUILD_STATE),
                  mock.patch("app.config.drive_candidates", return_value=[])):
            p.start()
            self.addCleanup(p.stop)
        web = self.settings.state / "web"
        web.mkdir(parents=True)
        (web / "index.html").write_text("<p>hi</p>", encoding="utf-8")
        self.app = server.App(self.settings, self.settings.state / "settings.json", web=web)
        self.httpd = server.make_server(self.app, 0)
        self.base = f"http://127.0.0.1:{self.httpd.server_address[1]}"
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        self.addCleanup(self.httpd.server_close)
        self.addCleanup(self.httpd.shutdown)
        self.app.refresh_in_background = lambda: None

    def call(self, path, body=None, raw=False, data=None):
        sent = None if body is None else json.dumps(body).encode()
        req = urllib.request.Request(self.base + path, data=data if data is not None else sent,
                                     headers={} if body is None and data is None else
                                     {"Content-Type": "application/json"},
                                     method="GET" if body is None and data is None else "POST")
        try:
            with urllib.request.urlopen(req, timeout=20) as resp:
                content, code, headers = resp.read(), resp.status, resp.headers
        except urllib.error.HTTPError as err:
            content, code, headers = err.read(), err.code, err.headers
            err.close()
        return code, (content if raw else json.loads(content or b"null")), headers

    def test_screen_lists_levels_and_targets(self):
        code, body, _ = self.call("/api/rosters")
        self.assertEqual(code, 200)
        self.assertEqual([lv["key"] for lv in body["levels"]], ["mlb", "classic", "aaa", "aa", "higha", "other", "free"])
        self.assertEqual(body["teams"][0]["full"], "Springfield Isotopes")
        self.assertEqual(body["target"], ed.MY_ROSTERS)
        self.assertEqual(body["targets"][0], {"id": ed.MY_ROSTERS, "name": ed.MY_ROSTERS, "on": False, "new": True})
        self.assertIn("Careers", body["careers"])
        code, team, _ = self.call("/api/rosters/team?t=0")
        self.assertEqual((code, len(team["pitchers"]), len(team["hitters"])), (200, 6, 10))
        code, free, _ = self.call("/api/rosters/team?t=free")
        self.assertIn("Ruth", [p["last"] for p in free["hitters"]])
        code, player, _ = self.call("/api/rosters/player?i=32")
        self.assertEqual((player["first"], player["edited"]), ("Babe", False))
        self.assertEqual(player["faces"], [{"folder": "RUTH_BABE", "pack": FACE, "name": "ruth_babe-color"}])
        code, found, _ = self.call("/api/rosters/search?q=gehrig")
        self.assertEqual([p["last"] for p in found["players"]], ["Gehrig"])

    def test_edit_through_api_saves_to_my_rosters(self):
        before = self.snapshot()
        code, body, _ = self.call("/api/rosters/edit", {"op": "player", "i": 0,
                                                        "values": {"number": 42, "ratings": {"speed": 90}}})
        self.assertEqual((code, body["target"]), (200, ed.MY_ROSTERS), body)
        self.assertEqual(body["message"], "Saved the player in My Rosters.")
        code, body, _ = self.call("/api/rosters/edit", {"op": "team", "t": 0, "values": {"city": "Gotham"}})
        self.assertEqual(code, 200, body)
        self.assertEqual(self.snapshot(), before)          # nothing in the game changed
        doc = json.loads(ed.edits_path(self.settings.mods / ed.MY_ROSTERS).read_text(encoding="utf-8"))
        self.assertEqual(doc["teams"][0]["rename"], {"city": "Gotham"})
        self.assertEqual(doc["teams"][0]["players"][0]["number"], 42)
        code, team, _ = self.call("/api/rosters/team?t=0")
        self.assertEqual((team["city"], team["from"]), ("Gotham", [ed.MY_ROSTERS]))
        code, player, _ = self.call("/api/rosters/player?i=0")
        self.assertEqual((player["number"], player["ratings"]["speed"], player["edited"]), (42, 90, True))
        code, body, _ = self.call("/api/rosters/edit", {"op": "player", "i": 0, "values": {"number": 120}})
        self.assertEqual((code, body["error"]), (400, "The number must be from 0 to 99."))
        code, body, _ = self.call("/api/rosters/edit", {"op": "dance"})
        self.assertEqual(code, 400)

    def test_busy_refuses_edit(self):
        self.app.session.status = "applying"
        try:
            code, body, _ = self.call("/api/rosters/edit", {"op": "team", "t": 0, "values": {"city": "X"}})
        finally:
            self.app.session.status = "idle"
        self.assertEqual(code, 409)
        self.assertFalse((self.settings.mods / ed.MY_ROSTERS).exists())
        self.assertIn(launcher.BUSY and "applying", body["error"])

    def test_import_and_export_through_api(self):
        code, raw, headers = self.call("/api/rosters/export?teams=0", raw=True)
        self.assertEqual(code, 200)
        self.assertIn("attachment", headers["Content-Disposition"])
        doc = json.loads(raw)
        self.assertEqual(doc["teams"][0]["team"], "Springfield Isotopes")
        doc["teams"][0]["players"][0]["number"] = 55
        code, body, _ = self.call("/api/rosters/import", {"name": "mine.json", "text": json.dumps(doc)})
        self.assertEqual((code, body["file"]), (200, "mine.json"), body)
        code, player, _ = self.call("/api/rosters/player?i=0")
        self.assertEqual(player["number"], 55)
        code, body, _ = self.call("/api/rosters/import", {"name": "bad.json", "text": "{"})
        self.assertEqual((code, body["error"]), (400, "bad.json is not readable JSON. " + ed.WHAT_IMPORT_TAKES))
        # a JSON file of another kind (a mod.json, say) says what the button takes instead of only "no teams list"
        code, body, _ = self.call("/api/rosters/import", {"name": "mod.json", "text": '{"name": "Clubhouse"}'})
        self.assertEqual(code, 400)
        self.assertEqual(body["error"], "mod.json is not a roster file. " + ed.WHAT_IMPORT_TAKES)
        self.assertIn("EXPORT ALL 30 MLB TEAMS", ed.WHAT_IMPORT_TAKES)
        self.assertIn("SAVE A SAMPLE FILE TO EDIT", ed.WHAT_IMPORT_TAKES)
        code, raw, _ = self.call("/api/rosters/sample", raw=True)
        self.assertEqual(rosters.check_doc(json.loads(raw)), [])
        code, raw, _ = self.call("/api/rosters/export?teams=mlb", raw=True)
        self.assertEqual(len(json.loads(raw)["teams"]), 30)

    def test_picture_upload_cap(self):
        code, body, _ = self.call("/api/rosters/picture", {"pack": FACE, "name": "ruth_babe-color",
                                                           "png": base64.b64encode(PNG).decode()})
        self.assertEqual(code, 200, body)
        self.assertTrue((self.settings.mods / ed.MY_ROSTERS / "textures" / FACE / "ruth_babe-color.png").is_file())
        code, raw, headers = self.call(f"/api/rosters/picture?pack={FACE}&name=ruth_babe-color", raw=True)
        self.assertEqual((code, raw, headers["Content-Type"]), (200, PNG, "image/png"))
        code, body, _ = self.call("/api/rosters/picture/forget", {"pack": FACE, "name": "ruth_babe-color"})
        self.assertEqual(code, 200, body)
        # the picture's own cap is larger than the API's usual one, and still a cap (the body is never read)
        port = self.httpd.server_address[1]
        head = {"Host": f"127.0.0.1:{port}", "Content-Type": "application/json"}
        self.assertEqual(self.raw_post("/api/rosters/picture", dict(head, **{"Content-Length": str(25 << 20)})), 413)
        self.assertEqual(self.raw_post("/api/rosters/edit", dict(head, **{"Content-Length": str(2 << 20)})), 413)

    def raw_post(self, path, headers):
        conn = http.client.HTTPConnection("127.0.0.1", self.httpd.server_address[1], timeout=10)
        self.addCleanup(conn.close)
        conn.putrequest("POST", path, skip_accept_encoding=True)
        for key, value in headers.items():
            conn.putheader(key, value)
        conn.endheaders(b"")
        return conn.getresponse().status

    def test_builder_names_and_target(self):
        code, body, _ = self.call("/api/rosters/builder-names")
        self.assertEqual(body["cities"]["rows"], [["Akron", "1001"], ["Alaska", "1002"]])
        code, body, _ = self.call("/api/rosters/builder-names", {"kind": "cities", "texts": ["Akron", "Boise"]})
        self.assertEqual(code, 200, body)
        self.assertEqual(self.call("/api/rosters/builder-names")[1]["cities"]["from"], ed.MY_ROSTERS)
        self.roster_mod("Other", {"a.json": recipe()})
        code, body, _ = self.call("/api/rosters/target", {"id": "Other"})
        self.assertEqual((code, body), (200, {"target": "Other"}))
        code, body, _ = self.call("/api/rosters/target", {"id": "nope"})
        self.assertEqual(code, 400)
        self.assertEqual(self.call("/api/rosters")[1]["target"], "Other")

    def test_every_refused_post_leaves_no_mod_and_the_library_as_it_was(self):
        library_file = self.settings.state / "library.json"
        for path, body in (("/api/rosters/edit", {"op": "player", "i": 0, "values": {"number": 120}}),
                           ("/api/rosters/edit", {"op": "team", "t": 0, "values": {"city": ""}}),
                           ("/api/rosters/edit", {"op": "move", "i": 0, "to": 999}),
                           ("/api/rosters/edit", {"op": "forget-player", "i": 0}),
                           ("/api/rosters/edit", {"op": "forget-team", "t": 0}),
                           ("/api/rosters/edit", {"op": "arcade", "values": {"bat": 1}}),
                           ("/api/rosters/edit", {"op": "dance"}),
                           ("/api/rosters/import", {"name": "x.json", "text": "[]"}),
                           ("/api/rosters/import", {"name": "x.json", "text": "{"}),
                           ("/api/rosters/builder-names", {"kind": "names", "texts": [""]}),
                           ("/api/rosters/builder-names", {"kind": "names", "texts": ["Aces", "Bats"]}),
                           ("/api/rosters/picture", {"pack": FACE, "name": "nobody",
                                                     "png": base64.b64encode(PNG).decode()}),
                           ("/api/rosters/picture", {"pack": FACE, "name": "ruth_babe-color", "png": "!!"}),
                           ("/api/rosters/picture/forget", {"pack": FACE, "name": "ruth_babe-color"}),
                           ("/api/rosters/target", {"id": "nope"})):
            code, reply, _ = self.call(path, body)
            if path.endswith("builder-names") and body["texts"] == ["Aces", "Bats"]:
                self.assertEqual(code, 200, reply)          # the game's own list: nothing to save, nothing made
            else:
                self.assertEqual(code, 400, (path, body, reply))
            self.assertFalse((self.settings.mods / ed.MY_ROSTERS).exists(), (path, body))
            self.assertFalse(library_file.exists(), (path, body))

    def test_random_name_and_gear_names(self):
        code, body, _ = self.call("/api/rosters/random-name")
        self.assertEqual(code, 200)
        self.assertIn(body["first"], ("Abe", "Zed"))
        code, player, _ = self.call("/api/rosters/player?i=0")
        self.assertEqual(player["gear_names"], {})          # the made-up game has no equipment list
        self.assertTrue(player["can_rename"])                 # he has an id of his own

    def test_view_is_kept_until_something_changes(self):
        screen = self.app and __import__("app.rosterscreen", fromlist=["x"]).screen_of(self.app)
        self.call("/api/rosters")
        kept = screen._kept[1]
        self.call("/api/rosters/team?t=0")
        self.assertIs(screen._kept[1], kept)
        self.call("/api/rosters/edit", {"op": "team", "t": 0, "values": {"city": "Gotham"}})
        self.call("/api/rosters/team?t=0")
        self.assertIsNot(screen._kept[1], kept)
        self.assertEqual(self.call("/api/rosters/team?t=0")[1]["city"], "Gotham")

    def test_unknown_route_404(self):
        self.assertEqual(self.call("/api/rosters/nothing")[0], 404)
        self.assertEqual(self.call("/api/rosters/player?i=x")[0], 400)

    def test_screens_say_which_rosters_are_changed(self):
        code, body, _ = self.call("/api/rosters")
        self.assertEqual(body["base"], "You are changing the game's own rosters.")
        club = club_players(self.players)
        rdata, pdata = league_bytes(club, app=APP_SIZES)
        self.pack("Club", {rel: (rdata if "ROSTERS" in rel else pdata) for rel in rosters.ROSTER_FILES})
        code, body, _ = self.call("/api/rosters")
        self.assertEqual(body["base"], "You are changing the rosters from Club; your changes go on top of them.")
        note = next(m for m in self.app.state(False)["mods"] if m["id"] == "Club")["roster_note"]
        self.assertEqual(note, "The ROSTERS screen shows and changes these rosters; your changes there go on top "
                               "of them.")
        code, found, _ = self.call("/api/rosters/search?q=draft")
        i = found["players"][0]["i"]
        code, out, _ = self.call("/api/rosters/edit", {"op": "player", "i": i, "values": {"overall": 91}})
        self.assertEqual(code, 200, out)
        entry = self.written()["teams"][0]["players"][0]
        self.assertEqual(entry["match"], {"first": "Draft", "last": "Pick", "from": "Club"})
        mine = next(m for m in self.app.state(False)["mods"] if m["id"] == ed.MY_ROSTERS)["roster_note"]
        self.assertEqual(mine, "The ROSTERS screen saves your changes in this mod.")
        self.assertEqual(ed.roster_note(self.mod("Club"), False),
                         "Switch this mod on to see and change its rosters on the ROSTERS screen.")



if __name__ == "__main__":
    import unittest
    unittest.main()
