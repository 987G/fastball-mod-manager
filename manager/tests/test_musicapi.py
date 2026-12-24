"""The MUSIC+ tab's API (/api/music/..., app/musicapi.py) through a running manager: the MP3 stream with ranges,
refusals, writes, and the sync / find-starts jobs."""
import dataclasses
import http.client
import json
import shutil
import tempfile
import threading
import time
import unittest
import urllib.error
from pathlib import Path
from types import SimpleNamespace
from unittest import mock
from urllib.parse import quote

from app import config, musicapi, server
from app.music import state
from app.rostereditor import View


class P:
    def __init__(self, i, pid, first, last, jersey=7, bats=0, team=0):
        self.i, self.id, self.first, self.last, self.team, self.pos = i, pid, first, last, team, 0
        self._bits = {"jersey": jersey, "bats": bats, "throws": 0}

    def bits(self, name):
        return self._bits[name]

    def rating(self, name):
        return 50


def fake_view(*players):
    team = SimpleNamespace(index=0, city="Boston", name="Sox", short="BOS", full="Boston Sox")
    league = SimpleNamespace(players=list(players), teams=[team],
                             roster_of=lambda t: SimpleNamespace(slots=[0] * 30 + [p.i + 1 for p in players]))
    return View(league=league)


class Harness(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        root = Path(self._tmp.name)
        self.root = root
        (root / "mods").mkdir()
        web = root / "web"
        web.mkdir()
        (web / "index.html").write_text("<p>hi</p>", encoding="utf-8")
        self.songs = root / "songs"
        self.songs.mkdir()
        (root / "secret.txt").write_text("secret", encoding="utf-8")
        self.settings = dataclasses.replace(config.Settings(), game=root / "game", mods=root / "mods",
                                            state=root / "state", build_out=root / "build",
                                            build_wt=root / "build-wt", profile_override=None,
                                            always_combined_exe=False)
        self.addCleanup(mock.patch.stopall)
        mock.patch("app.procs.running_games", return_value=[]).start()
        mock.patch("app.config.drive_candidates", return_value=[]).start()
        self.view = fake_view(P(0, 10, "Mookie", "Betts"), P(1, 11, "Aaron", "Judge"))
        mock.patch.object(musicapi, "_view_of", side_effect=lambda app: self.view).start()
        mock.patch.object(musicapi, "_songs_folder", side_effect=lambda app: self.songs).start()
        mock.patch.object(musicapi, "FINDER", None).start()
        mock.patch.object(musicapi, "FETCH", None).start()
        mock.patch.object(musicapi, "SLEEP", lambda s: None).start()
        self.app = server.App(self.settings, root / "state" / "settings.json", web=web)
        self.httpd = server.make_server(self.app, 0)
        self.port = self.httpd.server_address[1]
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        self.addCleanup(self.httpd.server_close)
        self.addCleanup(self.httpd.shutdown)

    def raw(self, method, path, body=None, headers=None, ctype=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=20)
        h = dict(headers or {})
        data = None
        if body is not None:
            data, ctype = json.dumps(body).encode(), "application/json"
        if ctype:
            h["Content-Type"] = ctype
        if data is None and method == "POST":
            data = b"{}"
        conn.request(method, path, body=data, headers=h)
        r = conn.getresponse()
        out = (r.status, dict(r.getheaders()), r.read())
        conn.close()
        return out

    def call(self, path, body=None):
        code, headers, raw = self.raw("GET" if body is None else "POST", path, body)
        kind = headers.get("Content-Type", "")
        return code, (json.loads(raw) if kind.startswith("application/json") else raw)

    def mp3(self, name, size=100):
        p = self.songs / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes((bytes(range(256)) * (size // 256 + 1))[:size])
        return name

    def wait_job(self):
        for _ in range(300):
            st = self.call("/api/music/state")[1]
            if not st["job"]["running"]:
                return st
            time.sleep(0.02)
        self.fail("the job never finished")


class FileTests(Harness):
    def test_file_range_206(self):
        self.mp3("a.mp3", 100)
        data = (self.songs / "a.mp3").read_bytes()
        code, h, body = self.raw("GET", "/api/music/file?name=a.mp3", headers={"Range": "bytes=10-19"})
        self.assertEqual(code, 206)
        self.assertEqual(h["Content-Range"], "bytes 10-19/100")
        self.assertEqual(h["Content-Type"], "audio/mpeg")
        self.assertEqual(body, data[10:20])
        code, h, body = self.raw("GET", "/api/music/file?name=a.mp3", headers={"Range": "bytes=90-"})
        self.assertEqual((code, body, h["Content-Range"]), (206, data[90:], "bytes 90-99/100"))
        code, h, body = self.raw("GET", "/api/music/file?name=a.mp3", headers={"Range": "bytes=-5"})
        self.assertEqual((code, body, h["Content-Range"]), (206, data[95:], "bytes 95-99/100"))
        code, h, body = self.raw("GET", "/api/music/file?name=a.mp3")
        self.assertEqual((code, body, h["Content-Type"]), (200, data, "audio/mpeg"))
        self.assertEqual(h["Accept-Ranges"], "bytes")

    def test_range_out_of_bounds(self):
        self.mp3("a.mp3", 100)
        data = (self.songs / "a.mp3").read_bytes()
        code, h, _ = self.raw("GET", "/api/music/file?name=a.mp3", headers={"Range": "bytes=100-"})
        self.assertEqual((code, h["Content-Range"]), (416, "bytes */100"))
        code, h, _ = self.raw("GET", "/api/music/file?name=a.mp3", headers={"Range": "bytes=500-600"})
        self.assertEqual(code, 416)
        code, h, body = self.raw("GET", "/api/music/file?name=a.mp3", headers={"Range": "bytes=90-900"})
        self.assertEqual((code, body, h["Content-Range"]), (206, data[90:], "bytes 90-99/100"))
        code, h, body = self.raw("GET", "/api/music/file?name=a.mp3", headers={"Range": "bytes=-900"})
        self.assertEqual((code, body), (206, data))
        for bad in ("bytes=abc", "bytes=5-2", "bytes=0-1,5-6", "items=0-5", "bytes=-", "garbage"):
            code, h, body = self.raw("GET", "/api/music/file?name=a.mp3", headers={"Range": bad})
            self.assertEqual((code, body), (200, data), bad)

    def test_file_outside_folder_refused(self):
        self.mp3("a.mp3")
        for name in ("../secret.txt", "..\\secret.txt", "sub/../../secret.txt", str(self.root / "secret.txt"),
                     "C:/Windows/win.ini", "C:secret.txt", "/etc/passwd", "", "a.mp3\x00.txt"):
            code, _, body = self.raw("GET", "/api/music/file?name=" + quote(name))
            self.assertIn(code, (400, 404), name)
            self.assertNotIn(b"secret", body)
        code, _, _ = self.raw("GET", "/api/music/file?name=missing.mp3")
        self.assertEqual(code, 404)
        self.mp3("sub/b.mp3")
        code, _, _ = self.raw("GET", "/api/music/file?name=sub/b.mp3")
        self.assertEqual(code, 200)


class WriteTests(Harness):
    def test_post_needs_json(self):
        code, _, _ = self.raw("POST", "/api/music/pick", ctype="text/plain")
        self.assertEqual(code, 415)
        code, _, _ = self.raw("POST", "/api/music/pick", ctype="application/x-www-form-urlencoded")
        self.assertEqual(code, 415)

    def test_foreign_host_refused(self):
        code, _, _ = self.raw("GET", "/api/music/state", headers={"Host": "evil.example"})
        self.assertEqual(code, 403)

    def test_writes_refused_while_building(self):
        for status in ("applying", "building", "starting"):
            self.app.session.status = status
            for path, body in (("pick", {"i": 0, "id": 10, "last": "Betts", "role": "walkup", "value": None}),
                               ("playlist", {"name": "x", "files": []}), ("start", {"file": "a", "seconds": 1}),
                               ("made", {}), ("sync", {}), ("find-starts", {}), ("open-songs", {})):
                code, out = self.call("/api/music/" + path, body)
                self.assertEqual(code, 409, (status, path))
                self.assertIn("Cannot change Music+", out["error"])
            self.assertEqual(self.call("/api/music/state")[0], 200)
        self.app.session.status = "running"          # a running game: changes play from the next game
        self.mp3("a.mp3")
        code, out = self.call("/api/music/pick", {"i": 0, "id": 10, "last": "Betts", "role": "walkup", "value": {"songs": ["a.mp3"]}})
        self.assertEqual(code, 200, out)

    def test_pick_and_team_and_player(self):
        self.mp3("a.mp3")
        code, out = self.call("/api/music/pick",
                              {"i": 0, "id": 10, "last": "Betts", "role": "walkup", "value": {"songs": ["a.mp3", "gone.mp3"]}})
        self.assertEqual(code, 200, out)
        code, p = self.call("/api/music/player?i=0")
        self.assertEqual(code, 200)
        w = p["walkup"]
        self.assertEqual(w["source"], "pick")
        self.assertEqual([(s["file"], s["missing"]) for s in w["songs"]], [("a.mp3", False), ("gone.mp3", True)])
        self.assertEqual(p["entrance"]["source"], "none")
        code, t = self.call("/api/music/team?t=0")
        self.assertEqual(code, 200)
        rows = {r["i"]: r for r in t["hitters"]}
        self.assertEqual(rows[0]["walkup"]["source"], "pick")
        self.assertEqual(rows[1]["walkup"]["source"], "none")
        self.assertEqual(self.call("/api/music/pick", {"i": 0, "id": 10, "last": "Betts", "role": "walkup", "value": None})[0], 200)
        self.assertEqual(self.call("/api/music/player?i=0")[1]["walkup"]["source"], "none")

    def test_bad_pick_refused(self):
        for body in ({"i": 9, "role": "walkup", "value": None}, {"i": "x", "role": "walkup", "value": None},
                     {"i": 0, "id": 10, "last": "Betts", "role": "dance", "value": None}, {"i": 0, "id": 10, "last": "Betts", "role": "walkup", "value": 5},
                     {"i": 0, "id": 10, "last": "Betts", "role": "walkup", "value": {"songs": ["../secret.txt"]}},
                     {"i": 0, "id": 10, "last": "Betts", "role": "walkup", "value": {"songs": ["C:/x.mp3"]}}):
            code, out = self.call("/api/music/pick", body)
            self.assertEqual(code, 400, body)
            self.assertTrue(out["error"].endswith("."), out)

    def test_skipped_pick_shows_reason(self):
        self.mp3("a.mp3")
        self.call("/api/music/pick", {"i": 0, "id": 10, "last": "Betts", "role": "walkup", "value": {"songs": ["a.mp3"]}})
        self.view = fake_view(P(0, 10, "Jose", "Ramirez"), P(1, 11, "Aaron", "Judge"))
        code, st = self.call("/api/music/teams")
        self.assertEqual(code, 200)
        self.assertEqual(len(st["skipped"]), 1)
        self.assertIn("now holds someone else", st["skipped"][0]["reason"])

    def test_playlists(self):
        self.mp3("a.mp3")
        self.assertEqual(self.call("/api/music/playlist", {"name": "Rock", "files": ["a.mp3", "no.mp3"]})[0], 200)
        out = self.call("/api/music/playlists")[1]
        self.assertEqual([(s["file"], s["missing"]) for s in out["playlists"]["Rock"]],
                         [("a.mp3", False), ("no.mp3", True)])
        self.assertEqual(self.call("/api/music/playlist", {"old": "Rock", "new": "Metal"})[0], 200)
        self.assertEqual(list(self.call("/api/music/playlists")[1]["playlists"]), ["Metal"])
        self.assertEqual(self.call("/api/music/playlist", {"old": "Nope", "new": "X"})[0], 400)
        self.call("/api/music/pick", {"i": 0, "id": 10, "last": "Betts", "role": "walkup", "value": {"playlist": "Metal"}})
        self.assertEqual(self.call("/api/music/player?i=0")[1]["walkup"]["source"], "playlist")
        self.call("/api/music/playlist", {"name": "Metal", "files": []})
        self.assertEqual(self.call("/api/music/playlists")[1]["playlists"], {})

    def test_start_saved_as_yours(self):
        self.mp3("sub/a.mp3")
        code, out = self.call("/api/music/start", {"file": "sub/a.mp3", "seconds": 42.5})
        self.assertEqual(code, 200, out)
        entry = state.load(self.settings, "starts", {})["sub/a.mp3"]
        self.assertEqual((entry["method"], entry["seconds"]), ("user", 42.5))
        songs = self.call("/api/music/songs")[1]["songs"]
        self.assertEqual(songs[0]["start"], {"seconds": 42.5, "by": "yours"})
        for body in ({"file": "sub/a.mp3", "seconds": -1}, {"file": "sub/a.mp3", "seconds": "x"},
                     {"file": "sub/a.mp3", "seconds": 1e999}, {"file": "../secret.txt", "seconds": 1},
                     {"file": "missing.mp3", "seconds": 1}):
            self.assertEqual(self.call("/api/music/start", body)[0], 400, body)
        self.assertEqual(self.call("/api/music/start", {"file": "sub/a.mp3", "seconds": None})[0], 200)
        self.assertEqual(state.load(self.settings, "starts", {}), {})

    def test_rtts_row_of_the_export_not_listed_twice(self):
        export = state.folder(self.settings) / "roster-export.tsv"
        export.write_text("id\tlast\tteam\tjersey\tage\tposition\tbats\trtts\n"
                          "65535\tMe\t3\t9\t20\t1\t0\t1\n65535\tSmith\t-1\t7\t20\t1\t1\t0\n", encoding="utf-8")
        out = self.call("/api/music/made")[1]
        self.assertEqual([(p["last"], p.get("maybe_rtts", False)) for p in out["players"]], [("Smith", False)])
        export.write_text("id\tlast\tteam\tjersey\tage\tposition\tbats\n"       # an older runtime: no rtts column
                          "65535\tMe\t3\t9\t20\t1\t0\n", encoding="utf-8")
        out = self.call("/api/music/made")[1]
        self.assertEqual([(p["last"], p.get("maybe_rtts", False)) for p in out["players"]], [("Me", True)])

    def test_pick_refused_when_the_spot_holds_someone_else(self):
        self.mp3("a.mp3")
        for who in ({"id": 10, "last": "Judge"}, {"id": 11, "last": "Betts"}, {}):
            code, out = self.call("/api/music/pick", dict({"i": 0, "role": "walkup", "value": {"songs": ["a.mp3"]}}, **who))
            self.assertEqual(code, 409, who)
            self.assertIn("holds someone else", out["error"])
        self.assertEqual(state.load(self.settings, "picks", {}), {})

    def test_unreadable_picks_or_starts_refused_and_kept(self):
        self.mp3("a.mp3")
        self.assertEqual(self.call("/api/music/pick", {"i": 0, "id": 10, "last": "Betts", "role": "walkup",
                                                       "value": {"songs": ["a.mp3"]}})[0], 200)
        self.assertEqual(self.call("/api/music/start", {"file": "a.mp3", "seconds": 3})[0], 200)
        files = {n: (state.folder(self.settings) / (n + ".json")) for n in ("picks", "starts")}
        before = {n: f.read_text(encoding="utf-8") for n, f in files.items()}
        real = Path.read_text

        def locked(self_, *a, **k):
            if self_.name in ("picks.json", "starts.json"):
                raise PermissionError("locked")
            return real(self_, *a, **k)
        with mock.patch.object(Path, "read_text", locked):
            code, out = self.call("/api/music/pick", {"i": 1, "id": 11, "last": "Judge", "role": "walkup",
                                                      "value": {"songs": ["a.mp3"]}})
            self.assertEqual((code, out["error"]), (409, "Music+ could not read your saved picks, so nothing was "
                                                         "changed; try again."))
            code, out = self.call("/api/music/playlist", {"name": "Rock", "files": ["a.mp3"]})
            self.assertEqual(code, 409)
            code, out = self.call("/api/music/start", {"file": "a.mp3", "seconds": 5})
            self.assertEqual((code, out["error"]), (409, "Music+ could not read your saved start points, so nothing "
                                                         "was changed; try again."))
        self.assertEqual({n: f.read_text(encoding="utf-8") for n, f in files.items()}, before)

    def test_new_playlist_with_a_taken_name_refused(self):
        self.mp3("a.mp3")
        self.mp3("b.mp3")
        self.assertEqual(self.call("/api/music/playlist", {"name": "Rock", "files": ["a.mp3"], "new": True})[0], 200)
        code, out = self.call("/api/music/playlist", {"name": "Rock", "files": ["b.mp3"], "new": True})
        self.assertEqual((code, out["error"]), (409, "There is already a playlist called Rock."))
        got = self.call("/api/music/playlists")[1]["playlists"]
        self.assertEqual([s["file"] for s in got["Rock"]], ["a.mp3"])
        self.assertEqual(self.call("/api/music/playlist", {"name": "Rock", "files": ["b.mp3"]})[0], 200)   # an edit

    def test_mod_changes_wait_for_downloads_and_a_running_game(self):
        for status in ("downloading", "removing", "running"):
            self.app.session.status = status
            for path in ("switch-on", "bring-back"):
                code, out = self.call("/api/music/" + path, {})
                self.assertEqual(code, 409, (status, path))
                self.assertIn("Cannot change Music+", out["error"])
        for job, words in (("changing", "the offline extras are being changed"), ("updating", "everything is being updated"),
                           (None, "mods are being downloaded")):
            with self.subTest(job):
                self.app.changing = self.app.updating = None
                if job:
                    setattr(self.app, job, threading.Event())
                    getattr(self.app, job).back = None   # updateall.Run: not going back to an older Fastball
                self.app.session.status = "downloading"
                self.assertEqual(self.call("/api/music/switch-on", {})[1]["error"],
                                 f"Cannot change Music+ while {words}; wait for it to finish.")
        self.app.session.status = "downloading"            # picks do not touch the mods folder
        self.mp3("a.mp3")
        self.assertEqual(self.call("/api/music/start", {"file": "a.mp3", "seconds": 1})[0], 200)

    def test_made_players(self):
        out = self.call("/api/music/made")[1]
        self.assertFalse(out["exported"])
        self.assertIn("one game with Music+ on", out["message"])
        export = state.folder(self.settings) / "roster-export.tsv"
        export.write_text("id\tlast\tteam\tjersey\tage\tposition\tbats\n10\tBetts\t1\t50\t30\t8\t0\n"
                          "65535\tSmith\t-1\t7\t20\t1\t1\n", encoding="utf-8")
        self.mp3("m.mp3")
        out = self.call("/api/music/made")[1]
        self.assertTrue(out["exported"])
        self.assertEqual([(p["last"], p["jersey"], p["bats"]) for p in out["players"]], [("Smith", 7, "L")])
        body = {"last": "Smith", "jersey": 7, "bats": "L", "rtts": False, "role": "walkup",
                "value": {"songs": ["m.mp3"]}}
        self.assertEqual(self.call("/api/music/made", body)[0], 200)
        out = self.call("/api/music/made")[1]
        self.assertEqual([(s["file"], s["missing"]) for s in out["players"][0]["walkup"]["songs"]],
                         [("m.mp3", False)])
        self.assertEqual(self.call("/api/music/made", dict(body, role="x"))[0], 400)


class ReadTests(Harness):
    def test_open_songs_folder(self):
        with mock.patch.object(musicapi.actions, "open_folder") as op:
            code, out = self.call("/api/music/open-songs", {})
        self.assertEqual(code, 200, out)
        op.assert_called_once_with(self.songs)
        shutil.rmtree(self.songs)                      # not there yet: it is made, then opened
        with mock.patch.object(musicapi.actions, "open_folder") as op:
            self.assertEqual(self.call("/api/music/open-songs", {})[0], 200)
        self.assertTrue(self.songs.is_dir())
        err = musicapi.actions.ActionError("no", 404)
        with mock.patch.object(musicapi.actions, "open_folder", side_effect=err):
            code, out = self.call("/api/music/open-songs", {})
        self.assertEqual((code, out["error"].endswith(".")), (400, True))

    def test_missing_songs_counted_by_players(self):
        self.mp3("w.mp3")
        rows = {0: [({"title": "Have", "artists": ["A"], "spotify": "s1"}, str(self.songs / "w.mp3")),
                    ({"title": "Lack", "artists": ["B"], "spotify": "s2"}, None)],
                1: [({"title": "Lack", "artists": ["B"], "spotify": "s2"}, None)]}
        chosen = {(0, "walkup"): ("walkupdb", [self.songs / "w.mp3"])}
        with mock.patch.object(musicapi.lookup, "role_sources", return_value=(chosen, {}, rows)):
            out = self.call("/api/music/missing")[1]
        self.assertEqual(out["songs"], [{"title": "Lack", "artist": "B", "players": 2}])
        self.assertEqual(out["total"], 1)

    def test_missing_list_sends_every_song_not_a_capped_part(self):
        rows = {0: [({"title": f"T{n:03}", "artists": ["B"], "spotify": str(n)}, None) for n in range(342)]}
        with mock.patch.object(musicapi.lookup, "role_sources", return_value=({}, {}, rows)):
            out = self.call("/api/music/missing")[1]
        self.assertEqual((out["total"], len(out["songs"])), (342, 342))

    def test_walkupdb_source_and_missing_marked(self):
        self.mp3("w.mp3")
        rows = {0: [({"title": "Have", "artists": ["A"], "spotify": "s1"}, str(self.songs / "w.mp3")),
                    ({"title": "Lack", "artists": ["B"], "spotify": "s2"}, None)]}
        with mock.patch.object(musicapi.lookup, "walkupdb_songs", return_value=rows):
            p = self.call("/api/music/player?i=0")[1]
        self.assertEqual(p["walkup"]["source"], "walkupdb")
        self.assertEqual([(s["file"], s["title"], s["missing"]) for s in p["walkup"]["songs"]],
                         [("w.mp3", "Have", False), (None, "Lack", True)])
        self.assertIn("walk-up", p["entrance"]["note"])

    def test_missing_pick_falls_back_to_walkupdb_in_api(self):
        self.mp3("w.mp3")
        self.call("/api/music/pick", {"i": 0, "id": 10, "last": "Betts", "role": "walkup", "value": {"songs": ["gone.mp3"]}})
        rows = {0: [({"title": "Have", "artists": ["A"], "spotify": "s1"}, str(self.songs / "w.mp3"))]}
        with mock.patch.object(musicapi.lookup, "walkupdb_songs", return_value=rows):
            p = self.call("/api/music/player?i=0")[1]
        self.assertEqual(p["walkup"]["source"], "walkupdb")
        self.assertEqual([s["file"] for s in p["walkup"]["songs"]], ["w.mp3"])
        self.assertEqual([(s["file"], s["missing"]) for s in p["walkup"]["pick"]["songs"]], [("gone.mp3", True)])
        self.assertIn("ignores it", p["walkup"]["pick_skipped"])
        # with nothing else to play the pick itself shows, files marked missing
        with mock.patch.object(musicapi.lookup, "walkupdb_songs", return_value={}):
            p = self.call("/api/music/player?i=0")[1]
        self.assertEqual((p["walkup"]["source"], p["walkup"]["songs"][0]["missing"]), ("pick", True))

    def test_walkupdb_songs_without_files_still_show(self):
        rows = {0: [({"title": "Lack", "artists": ["B"], "spotify": "s2"}, None)]}
        with mock.patch.object(musicapi.lookup, "walkupdb_songs", return_value=rows):
            p = self.call("/api/music/player?i=0")[1]
        self.assertEqual(p["walkup"]["source"], "walkupdb")
        self.assertEqual([(s["title"], s["missing"]) for s in p["walkup"]["songs"]], [("Lack", True)])

    def test_walkupdb_duplicates_dropped_and_the_one_with_a_file_kept(self):
        self.mp3("w.mp3")
        dup = {"title": "Do Or Die", "artists": ["Afrojack"], "spotify": "s1"}
        rows = {0: [(dup, None), (dict(dup, spotify="s9"), str(self.songs / "w.mp3")),
                    ({"title": "Other", "artists": ["Afrojack"], "spotify": "s2"}, None), (dup, None)]}
        with mock.patch.object(musicapi.lookup, "walkupdb_songs", return_value=rows):
            p = self.call("/api/music/player?i=0")[1]
        self.assertEqual([(s["title"], s["missing"]) for s in p["walkup"]["songs"]],
                         [("Do Or Die", False), ("Other", True)])

    def test_bad_numbers_and_names_are_400(self):
        code, out = self.call("/api/music/pick", {"i": 1e999, "role": "walkup", "value": None})
        self.assertEqual(code, 400, out)
        self.assertTrue(out["error"].endswith("."))
        code, out = self.call("/api/music/playlist", {"old": ["x"], "new": "y"})
        self.assertEqual(code, 400, out)
        self.assertTrue(out["error"].endswith("."))
        self.assertEqual(self.call("/api/music/playlist", {"old": "x", "new": ["y"]})[0], 400)

    def test_state_counts(self):
        st = self.call("/api/music/state")[1]
        self.assertEqual(st["counts"], {"walkupdb": 0, "songs": 0, "no_start": 0, "picks": 0, "playlists": 0})
        self.assertTrue(st["installed"])
        self.assertFalse(st["setup"]["walkupdb"])
        self.assertFalse(st["job"]["running"])

    def test_unknown_route_and_bad_team(self):
        self.assertEqual(self.call("/api/music/nope")[0], 404)
        self.assertEqual(self.call("/api/music/team?t=99")[0], 404)
        self.assertEqual(self.call("/api/music/player?i=9")[0], 404)

    def test_songs_folder_lives_in_state_and_old_files_come_across(self):
        mod = self.root / "mods" / "walkup-music"
        (mod / "songs").mkdir(parents=True)
        (mod / "songs" / "a.mp3").write_bytes(b"old")
        (mod / "mod.json").write_text(json.dumps({"name": "Music+"}), encoding="utf-8")
        mock.patch.stopall()
        want = self.root / "state" / "music" / "songs"
        self.assertEqual(musicapi._songs_folder(self.app), want)
        self.assertEqual((want / "a.mp3").read_bytes(), b"old")
        self.assertTrue((mod / "songs" / "a.mp3").exists())


class SwitchTests(Harness):
    def put_mod(self, selected):
        mod = self.root / "mods" / "walkup-music"
        mod.mkdir()
        (mod / "mod.json").write_text(json.dumps({"name": "Music+"}), encoding="utf-8")
        (self.root / "state").mkdir(exist_ok=True)
        (self.root / "state" / "selection.json").write_text(json.dumps(selected), encoding="utf-8")

    def test_state_says_off_and_switch_on_turns_it_on(self):
        self.put_mod([])
        self.assertFalse(self.call("/api/music/state")[1]["on"])
        self.assertEqual(self.call("/api/music/switch-on", {})[0], 200)
        self.assertTrue(self.call("/api/music/state")[1]["on"])
        self.assertEqual(json.loads((self.root / "state" / "selection.json").read_text()), ["walkup-music"])

    def test_bring_back_calls_restore(self):
        with mock.patch.object(musicapi.builtin, "restore", return_value=True) as restore:
            self.assertEqual(self.call("/api/music/bring-back", {})[0], 200)
        restore.assert_called_once()
        with mock.patch.object(musicapi.builtin, "restore", return_value=False):
            self.assertEqual(self.call("/api/music/bring-back", {})[0], 409)


class JobTests(Harness):
    def test_sync_job_reports_progress(self):
        pages = [{"data": [{"id": 1, "name": "A B", "team": {"id": 1, "name": "X"}, "number": 3,
                            "songs": [{"title": "t", "artists": [{"name": "a"}], "spotify_id": "s"}]}],
                  "links": {"next": "https://walkupdb.com/api/players?page=2"}},
                 {"data": [{"id": 2, "name": "C D", "team": None, "number": 4, "songs": []}],
                  "links": {"next": None}}]
        calls = []
        gate = threading.Event()

        def fetch(url):
            calls.append(url)
            if len(calls) == 2:
                gate.wait(5)
            return pages[len(calls) - 1]
        musicapi.FETCH = fetch
        code, out = self.call("/api/music/sync", {})
        self.assertEqual(code, 200, out)
        job = self.call("/api/music/state")[1]["job"]
        self.assertTrue(job["running"])
        self.assertEqual(job["kind"], "sync")
        code, out = self.call("/api/music/sync", {})
        self.assertEqual(code, 409)
        self.assertIn("already", out["error"])
        self.assertEqual(self.call("/api/music/find-starts", {})[0], 409)
        for _ in range(200):
            if "page 1" in self.call("/api/music/state")[1]["job"]["message"]:
                break
            time.sleep(0.02)
        self.assertIn("page 1", self.call("/api/music/state")[1]["job"]["message"])
        gate.set()
        st = self.wait_job()
        self.assertEqual(st["job"]["message"], "Done: 2 players from walkupdb.")
        self.assertFalse(st["job"]["failed"])
        self.assertEqual(st["counts"]["walkupdb"], 2)
        self.assertEqual(len(state.load(self.settings, "walkupdb", [])), 2)

    def test_state_carries_the_progress_fields_and_start_counts(self):
        st = self.call("/api/music/state")[1]
        self.assertEqual((st["job"]["eta"], st["job"]["estimated"], st["job"]["over"]), (None, False, False))
        self.assertIsNone(st["walkupdb_updated"])
        self.assertEqual(st["counts"]["no_start"], 0)
        for n in ("a.mp3", "b.mp3"):
            self.mp3(n)
        state.save(self.settings, "starts", {"a.mp3": {"seconds": 9.0, "method": "user"}})
        self.call("/api/music/songs")                                   # scans the folder into the index
        state.save(self.settings, "walkupdb", [{"id": 1}])
        st = self.call("/api/music/state")[1]
        self.assertEqual((st["counts"]["songs"], st["counts"]["no_start"]), (2, 1))
        self.assertGreater(st["walkupdb_updated"], 0)

    def test_sync_job_state_carries_pages_left(self):
        musicapi.FETCH = lambda url: {"data": [], "links": {"next": None}}
        self.call("/api/music/sync", {})
        st = self.wait_job()
        self.assertEqual(st["job"]["total"], 225)
        self.assertTrue(st["job"]["estimated"])

    def test_sync_empty_keeps_old(self):
        state.save(self.settings, "walkupdb", [{"id": 9, "name": "Old"}])
        musicapi.FETCH = lambda url: {"data": [], "links": {"next": None}}
        self.call("/api/music/sync", {})
        st = self.wait_job()
        self.assertIn("kept", st["job"]["message"])
        self.assertEqual(st["counts"]["walkupdb"], 1)

    def test_sync_failure_is_one_sentence(self):
        def fetch(url):
            raise OSError("no network")
        musicapi.FETCH = fetch
        self.call("/api/music/sync", {})
        st = self.wait_job()
        self.assertTrue(st["job"]["failed"])
        self.assertEqual(st["job"]["message"], "The walkupdb sync stopped because walkupdb could not be reached, "
                                               "and the old list was kept.")
        self.assertNotIn("no network", st["job"]["message"])
        self.assertEqual(self.call("/api/music/sync", {})[0], 200)       # a new job may start afterwards
        self.wait_job()

    def test_sync_http_error_is_one_sentence(self):
        def fetch(url):
            raise urllib.error.HTTPError(url, 500, "boom secret", {}, None)
        musicapi.FETCH = fetch
        self.call("/api/music/sync", {})
        msg = self.wait_job()["job"]["message"]
        self.assertEqual(msg, "The walkupdb sync stopped because walkupdb answered with an error, "
                              "and the old list was kept.")

    def test_find_starts_skips_files_outside_folder(self):
        self.mp3("a.mp3")
        outside = self.root / "out.mp3"
        outside.write_bytes(b"x")
        link = self.songs / "link.mp3"
        try:
            link.symlink_to(outside)
        except (OSError, NotImplementedError):
            self.skipTest("no symlinks here")
        seen = []
        musicapi.FINDER = lambda files, progress: seen.extend(f.name for f in files) or {}
        self.call("/api/music/find-starts", {})
        self.wait_job()
        self.assertEqual(seen, ["a.mp3"])

    def test_nothing_starts_by_itself(self):
        called = []
        musicapi.FETCH = lambda url: called.append(url)
        for path in ("state", "teams", "songs", "playlists", "made"):
            self.call("/api/music/" + path)
        self.assertEqual(called, [])
        self.assertFalse(self.call("/api/music/state")[1]["job"]["running"])

    def test_find_starts_helper_not_built(self):
        code, out = self.call("/api/music/find-starts", {})
        self.assertEqual(code, 409)
        self.assertEqual(out["error"], "The start-point helper is not built yet.")

    def test_find_starts_uses_finder_and_keeps_yours(self):
        for n in ("a.mp3", "b.mp3", "c.mp3"):
            self.mp3(n)
        state.save(self.settings, "starts", {"a.mp3": {"seconds": 9.0, "method": "user"}})
        seen = []

        def finder(files, progress):
            seen.extend(f.name for f in files)
            progress(1, len(files))
            return {self.songs / "b.mp3": {"seconds": 12.5, "method": "preview", "confidence": 0.98765},
                    self.songs / "c.mp3": {"seconds": 4.0, "method": "guess", "confidence": 0.2},
                    self.songs / "a.mp3": {"seconds": 99.0, "method": "preview", "confidence": 1.0}}
        musicapi.FINDER = finder
        code, out = self.call("/api/music/find-starts", {})
        self.assertEqual(code, 200, out)
        st = self.wait_job()
        self.assertEqual(sorted(seen), ["b.mp3", "c.mp3"])
        starts = state.load(self.settings, "starts", {})
        self.assertEqual(starts["a.mp3"], {"seconds": 9.0, "method": "user"})
        self.assertEqual(starts["b.mp3"], {"seconds": 12.5, "method": "preview", "confidence": 0.988})
        self.assertEqual(starts["c.mp3"], {"seconds": 4.0, "method": "guess", "confidence": 0.2})
        self.assertEqual(st["job"]["message"], "Found start points for 2 songs.")
        got = {s["file"]: s["start"] for s in self.call("/api/music/songs")[1]["songs"]}
        self.assertEqual(got["a.mp3"], {"seconds": 9.0, "by": "yours"})
        self.assertEqual(got["b.mp3"], {"seconds": 12.5, "by": "found", "how": "preview"})
        self.assertEqual(got["c.mp3"], {"seconds": 4.0, "by": "found", "how": "guess"})

    def test_found_starts_saved_as_they_come_and_kept_when_it_stops(self):
        for n in ("a.mp3", "b.mp3", "c.mp3"):
            self.mp3(n)

        def finder(files, progress, found=None):
            found(self.songs / "a.mp3", {"seconds": 5.0, "method": "preview", "confidence": 0.9})
            raise RuntimeError("helper crashed")
        musicapi.FINDER = finder
        self.call("/api/music/find-starts", {})
        st = self.wait_job()
        self.assertTrue(st["job"]["failed"])
        self.assertIn("found before it stopped were kept", st["job"]["message"])
        self.assertEqual(state.load(self.settings, "starts", {})["a.mp3"]["seconds"], 5.0)

    def test_found_start_never_shadows_yours(self):
        self.mp3("sub/a.mp3")
        state.save(self.settings, "starts", {"a.mp3": {"seconds": 9.0, "method": "user"}})   # yours, old bare key
        musicapi.FINDER = lambda files, progress: {
            self.songs / "sub" / "a.mp3": {"seconds": 2.0, "method": "preview", "confidence": 1.0}}
        self.assertEqual(self.call("/api/music/find-starts", {})[1]["started"], False)   # yours counts for it
        self.assertEqual(state.load(self.settings, "starts", {}), {"a.mp3": {"seconds": 9.0, "method": "user"}})
        from app.music import jobs
        self.assertFalse(jobs.save_found(self.settings, self.songs, self.songs / "sub" / "a.mp3",
                                         {"seconds": 2.0, "method": "preview", "confidence": 1.0}))
        self.assertEqual(state.load(self.settings, "starts", {}), {"a.mp3": {"seconds": 9.0, "method": "user"}})

    def test_helper_looked_up_when_needed_not_at_import(self):
        musicapi.FINDER = musicapi.AUTO
        with mock.patch.object(musicapi.helper, "finder", return_value=None) as look:
            self.assertFalse(self.call("/api/music/state")[1]["setup"]["helper"])
            self.assertEqual(self.call("/api/music/find-starts", {})[0], 409)
        self.assertEqual(look.call_count, 2)
        with mock.patch.object(musicapi.helper, "finder", return_value=lambda files, progress: {}):
            self.assertTrue(self.call("/api/music/state")[1]["setup"]["helper"])

    def test_find_starts_drops_what_the_finder_cannot_vouch_for(self):
        for n in ("a.mp3", "b.mp3", "c.mp3", "d.mp3"):
            self.mp3(n)
        musicapi.FINDER = lambda files, progress: {
            self.songs / "a.mp3": {"seconds": float("nan"), "method": "preview", "confidence": 1.0},
            self.songs / "b.mp3": {"seconds": 3.0, "method": "user", "confidence": 1.0},
            self.songs / "c.mp3": 7.0,
            self.songs / "d.mp3": {"seconds": -1, "method": "guess", "confidence": 0.2}}
        self.call("/api/music/find-starts", {})
        st = self.wait_job()
        self.assertEqual(st["job"]["message"], "Found start points for 0 songs.")
        self.assertEqual(state.load(self.settings, "starts", {}), {})


if __name__ == "__main__":
    unittest.main()
