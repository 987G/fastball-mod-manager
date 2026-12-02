"""The SCOREBOARDS API (/api/create/scoreboards/..., app/scoreboardsapi.py, app/scoreboards.py) through a running
manager on a synthetic game: themes, drawing an overlay with edits, saving recipes and styles into mods, refusals
that make no mod, and the preview being what the layer writes at Play."""
import dataclasses
import json
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest import mock

from app import config, gamefiles, layer, mods, scoreboards, server
from app.layouts import assh, recipe
from tests.layout_fixture import make_lang
from tests.test_gamefiles import make_game
from tests.test_layouts_edits import theme

THEME = "NSW/UI/GAME/THEME1.NSW"
BUILD_STATE = {"exe": None, "built_from": None, "needed": {}, "up_to_date": False, "last_error": None}


class ScoreboardsApiTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        root = Path(self._tmp.name)
        self.original = theme()
        self.game = make_game(root, {THEME: self.original, "NSW/UI/GAME/THEME1.LANG_EN": make_lang({}, {}),
                                     "CHANGELIST.TXT": b"x"})
        (root / "mods").mkdir()
        web = root / "web"
        web.mkdir()
        (web / "index.html").write_text("<p>hi</p>", encoding="utf-8")
        self.settings = dataclasses.replace(config.Settings(), game=self.game, mods=root / "mods",
                                            state=root / "state", build_out=root / "build", setup=None,
                                            build_wt=root / "build-wt", profile_override=None,
                                            always_combined_exe=False)
        gamefiles.forget()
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
        lay = assh.Layout(self.original)
        a = lay.find("Scorebar")
        self.asset = f"{a.hash:08x}"
        self.circle = [n for n in lay.nodes(a) if n.kind == 0x18][1].off - a.body

    def call(self, path, body=None):
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(self.base + "/api/create/scoreboards/" + path, data=data,
                                     headers={"Content-Type": "application/json"} if data else {},
                                     method="POST" if data is not None else "GET")
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as err:
            got = json.loads(err.read())
            err.close()
            return err.code, got

    def state(self):
        return {"move": {"x": 40, "y": 700},
                "pieces": [{"texture": "plate", "color": "#112233"}],
                "nodes": [{"asset": self.asset, "node": self.circle, "dx": 5, "color": "#ff0000"},
                          {"asset": self.asset, "node": self.circle + 0x50, "hide": True}]}

    def mod_folders(self):
        return sorted(p.name for p in (Path(self._tmp.name) / "mods").iterdir())

    def test_themes_list(self):
        code, got = self.call("themes")
        self.assertEqual(code, 200)
        self.assertEqual([(t["id"], t["ok"]) for t in got["themes"]][:2], [("THEME1", True), ("THEME2", False)])
        code, got = self.call("theme?theme=THEME1")
        self.assertEqual([o["name"] for o in got["overlays"]], ["Scorebar"])
        self.assertEqual(got["pack"], "NSW/UI/GAME/THEME1.TEX")
        self.assertEqual(self.call("theme?theme=THEME9")[0], 400)

    def test_scene_route(self):
        code, got = self.call("draw", {"theme": "THEME1", "asset": "Scorebar", "state": self.state(),
                                       "game": {"outs": 1}})
        self.assertEqual(code, 200, got)
        self.assertEqual((got["frame"]["x"], got["frame"]["y"]), (40.0, 700.0))
        plate = got["nodes"][2]
        self.assertEqual(plate["colour"][:3], [0x11, 0x22, 0x33])
        circle = [n for n in got["nodes"] if n["key"] == f"{self.asset}:{self.circle}"][0]
        self.assertEqual((circle["x"], circle["colour"][:3]), (15.0, [255, 0, 0]))
        self.assertEqual([e.get("runs") is not None for e in got["entries"]], [True, False])
        code, got = self.call("tracks", {"theme": "THEME1", "asset": "Scorebar", "state": self.state(), "index": 0})
        self.assertEqual(code, 200, got)
        moved = [t for t in got["tracks"] if t["key"] == f"{self.asset}:{self.circle}" and t["prop"] == 0][0]
        self.assertEqual(moved["keys"], [[0, -45.0], [10, 15.0]])   # the circle's slide-in moved with it

    def test_save_recipe_into_mod(self):
        code, got = self.call("save", {"theme": "THEME1", "asset": "Scorebar", "state": self.state()})
        self.assertEqual(code, 200, got)
        folder = Path(self._tmp.name) / "mods" / got["mod_id"]
        saved = json.loads((folder / "layouts" / "theme1-scorebar.json").read_text(encoding="utf-8"))
        self.assertEqual(saved[0]["of"], recipe.sha1(self.original))
        self.assertEqual(saved[1], {"file": THEME, "asset": "Scorebar", "x": 40, "y": 700,
                                    "pieces": [{"texture": "plate", "color": "#112233"}]})
        self.assertTrue(got["mod_on"])
        self.assertIsNone(mods.blocked_reason(next(m for m in mods.load_all(self.settings) if m.id == got["mod_id"])))
        code, back = self.call("saved?theme=THEME1&asset=Scorebar")
        self.assertEqual(back["state"], self.state())

    def test_scene_after_build_matches_preview(self):
        code, got = self.call("save", {"theme": "THEME1", "asset": "Scorebar", "state": self.state()})
        self.assertEqual(code, 200, got)
        rel, original = scoreboards.original_layout(self.settings, "THEME1")
        preview = scoreboards.built(rel, original, scoreboards.entries(rel, "Scorebar", original, self.state()))
        wanted = [m for m in mods.load_all(self.settings) if m.id == got["mod_id"]]
        layer.sync(self.settings, wanted, lambda line: None)
        self.assertEqual((self.game / "game" / "romfs" / THEME).read_bytes(), preview)
        layer.sync(self.settings, [], lambda line: None)
        self.assertEqual((self.game / "game" / "romfs" / THEME).read_bytes(), self.original)

    def test_save_style_makes_mod(self):
        code, got = self.call("style", {"theme": "THEME1", "asset": "Scorebar", "state": self.state(),
                                        "name": "Night Strip"})
        self.assertEqual(code, 200, got)
        self.assertEqual(got["mod"], "Scorebug: Night Strip")
        folder = Path(self._tmp.name) / "mods" / got["mod_id"]
        style = json.loads((folder / "layouts" / "style.json").read_text(encoding="utf-8"))
        self.assertEqual(len(style), 1)
        self.assertEqual(set(style[0]), {"file", "of", "runs"})
        rel, original = scoreboards.original_layout(self.settings, "THEME1")
        preview = scoreboards.built(rel, original, scoreboards.entries(rel, "Scorebar", original, self.state()))
        self.assertEqual(scoreboards.built(rel, original, style), preview)
        mod = next(m for m in mods.load_all(self.settings) if m.id == got["mod_id"])
        self.assertIsNone(mods.blocked_reason(mod))
        self.assertTrue(got["mod_on"])
        # the same name again is refused and makes nothing
        before = self.mod_folders()
        code, got = self.call("style", {"theme": "THEME1", "asset": "Scorebar", "state": self.state(),
                                        "name": "Night Strip"})
        self.assertEqual(code, 400)
        self.assertEqual(self.mod_folders(), before)

    def test_style_with_scale_carries_its_copies(self):
        """SCALE copies the instanced pieces (assh.resize_overlay): a style made of it lists those copies ("clones"),
        so the style builds exactly what the preview shows."""
        state = dict(self.state(), move={"x": 40, "y": 700, "scale": 1.5})
        code, got = self.call("style", {"theme": "THEME1", "asset": "Scorebar", "state": state, "name": "Big Bug"})
        self.assertEqual(code, 200, got)
        folder = Path(self._tmp.name) / "mods" / got["mod_id"]
        style = json.loads((folder / "layouts" / "style.json").read_text(encoding="utf-8"))
        self.assertEqual(set(style[0]), {"file", "of", "runs", "clones"})
        self.assertEqual(len(style[0]["clones"]), 1)
        rel, original = scoreboards.original_layout(self.settings, "THEME1")
        preview = scoreboards.built(rel, original, scoreboards.entries(rel, "Scorebar", original, state))
        self.assertGreater(len(preview), len(original))
        self.assertEqual(scoreboards.built(rel, original, style), preview)
        self.assertIsNone(recipe.problem(style[0]))

    def test_saved_file_under_an_old_name_is_found(self):
        """A save made when the overlay went by its old name (layouts/<theme>-<old>.json and its .sandbox) is the one
        the screen opens and saves into again, so the mod doesn't end up with two files for one overlay."""
        folder = Path(self._tmp.name) / "saving"
        (folder / "layouts").mkdir(parents=True)
        (folder / "layouts" / "theme1-junk.json").write_text("[]", encoding="utf-8")
        (folder / "layouts" / "theme1-junk.sandbox").write_text(json.dumps({"move": {"x": 5}}), encoding="utf-8")
        self.assertEqual(scoreboards.saved_name(folder, "THEME1", "Real", "Junk"), "theme1-junk.json")
        self.assertEqual(scoreboards.read_saved(folder, "THEME1", "Real", "Junk"), {"move": {"x": 5}})
        self.assertEqual(scoreboards.saved_name(folder, "THEME1", "Real", ""), "theme1-real.json")
        self.assertEqual(scoreboards.saved_name(None, "THEME1", "Real", "Junk"), "theme1-real.json")
        (folder / "layouts" / "theme1-real.json").write_text("[]", encoding="utf-8")   # a save under the new name
        self.assertEqual(scoreboards.saved_name(folder, "THEME1", "Real", "Junk"), "theme1-real.json")

    def test_page_keeps_edits_in_game_terms(self):
        js = (Path(__file__).resolve().parent.parent / "web" / "scoreboards.js").read_text(encoding="utf-8")
        self.assertIn("nodeEdit(n.edit || n.key)", js)
        self.assertIn("(n.size / (n.scaled || 1))", js)
        self.assertIn('const OWN_SIZE = "In the overlay\'s own size, before SCALE.";', js)
        self.assertEqual(js.count("OWN_SIZE)"), 3)                    # MOVE X, MOVE Y and TEXT SIZE say so

    def test_scale_hint_says_it_works_on_every_theme(self):
        js = (Path(__file__).resolve().parent.parent / "web" / "scoreboards.js").read_text(encoding="utf-8")
        self.assertNotIn("Not every theme honours scale", js)
        self.assertIn("Draws the whole overlay this many times its size, on every theme.", js)

    def test_style_with_too_many_copies_is_refused(self):
        """A style is checked as Play checks it: one carrying more copies than a style may hold is refused with that
        sentence and makes no mod."""
        state = dict(self.state(), move={"x": 40, "y": 700, "scale": 1.5})
        with mock.patch.object(recipe, "MAX_CLONES", 0):
            code, got = self.call("style", {"theme": "THEME1", "asset": "Scorebar", "state": state, "name": "Many"})
        self.assertEqual((code, got.get("error")), (400, recipe.TOO_MANY))
        self.assertEqual(self.mod_folders(), [])

    def test_scale_out_of_range_says_so(self):
        for bad in (9, 0.1, 0):
            code, got = self.call("save", {"theme": "THEME1", "asset": "Scorebar",
                                           "state": {"move": {"x": 40, "y": 700, "scale": bad}}})
            self.assertEqual((code, got.get("error")), (400, "SCALE must be a number from 0.25 to 4."), bad)
        self.assertEqual(self.mod_folders(), [])
        js = (Path(__file__).resolve().parent.parent / "web" / "scoreboards.js").read_text(encoding="utf-8")
        self.assertIn('min: "0.25", max: "4"', js)

    def test_edit_a_shared_piece_after_scale(self):
        """With SCALE set, the drawn overlay's instanced pieces live in scaled copies. The draw list gives each piece
        its key in the game's own terms ("edit": the original piece) and the factor it is drawn at ("scaled"), so an
        edit is kept as unscaled values against the original piece: changing SCALE afterwards (to 2, back to 1, or
        off) keeps it."""
        rel, original = scoreboards.original_layout(self.settings, "THEME1")
        code, got = self.call("draw", {"theme": "THEME1", "asset": "Scorebar",
                                       "state": {"move": {"x": 40, "y": 700, "scale": 1.5}}})
        self.assertEqual(code, 200, got)
        base = assh.Layout(original)
        inst = [n for n in got["nodes"] if int(n["key"].split(":")[0], 16) not in base.by_hash]
        self.assertTrue(inst)
        piece = inst[0]
        self.assertEqual(piece["scaled"], 1.5)
        h, off = piece["edit"].split(":")
        self.assertIn(int(h, 16), base.by_hash)                   # the original piece
        mine = {"asset": h, "node": int(off), "color": "#ff0000", "dx": 10}
        src = base.by_hash[int(h, 16)]
        was = next(n for n in base.nodes(src) if n.off - src.body == int(off))
        for move in ({"x": 40, "y": 700, "scale": 1.5}, {"x": 40, "y": 700, "scale": 2},
                     {"x": 40, "y": 700, "scale": 1}, {"x": 40, "y": 700}, {}):
            with self.subTest(move=move):
                code, drawn = self.call("draw", {"theme": "THEME1", "asset": "Scorebar",
                                                 "state": {"move": move, "nodes": [mine]}})
                self.assertEqual(code, 200, drawn)
                hits = [n for n in drawn["nodes"] if n["edit"] == piece["edit"]]
                self.assertTrue(hits)
                k = move.get("scale", 1)
                for n in hits:
                    self.assertEqual(n["tint"] or n["colour"][:3], [255, 0, 0])
                    self.assertAlmostEqual(n["x"], (was.x + 10) * k, places=3)   # unscaled, then resized
                code, saved = self.call("save", {"theme": "THEME1", "asset": "Scorebar",
                                                 "state": {"move": move, "nodes": [mine]}})
                self.assertEqual(code, 200, saved)

    def test_save_refused_changes_nothing(self):
        bad = [{"theme": "THEME1", "asset": "Scorebar", "state": {"glow": 1}},
               {"theme": "THEME1", "asset": "Nowhere", "state": self.state()},
               {"theme": "THEME1", "asset": "Scorebar", "state": {"pieces": [{"texture": "plate", "opacity": 500}]}},
               {"theme": "THEME1", "asset": "Scorebar", "state": {"nodes": [{"asset": self.asset, "node": 3,
                                                                             "dx": 1}]}}]
        for body in bad:
            code, got = self.call("save", body)
            self.assertEqual(code, 400, body)
            self.assertTrue(got["error"].endswith("."), got)
            code, got = self.call("style", dict(body, name="X"))
            self.assertEqual(code, 400, body)
        code, got = self.call("style", {"theme": "THEME1", "asset": "Scorebar", "state": {}, "name": "Empty"})
        self.assertEqual(code, 400)
        code, got = self.call("style", {"theme": "THEME1", "asset": "Scorebar", "state": self.state(),
                                        "name": "a/b"})
        self.assertEqual(code, 400)
        self.assertEqual(self.mod_folders(), [])

    def test_save_nothing_changed_refused_and_makes_no_mod(self):
        code, got = self.call("save", {"theme": "THEME1", "asset": "Scorebar", "state": {}})
        self.assertEqual((code, got.get("error")), (400, "Nothing is changed yet."))
        self.assertEqual(self.mod_folders(), [])

    def test_style_name_trailing_dots_and_spaces_dropped(self):
        code, got = self.call("style", {"theme": "THEME1", "asset": "Scorebar", "state": self.state(),
                                        "name": "Night.. "})
        self.assertEqual(code, 200, got)
        self.assertEqual((got["mod"], got["mod_id"]), ("Scorebug: Night", "Scorebug - Night"))
        self.assertEqual(self.call("style", {"theme": "THEME1", "asset": "Scorebar", "state": self.state(),
                                             "name": " . "})[0], 400)

    def test_unreadable_layout_draws_a_plain_refusal(self):
        with mock.patch("app.layouts.scene.build", side_effect=assh.LayoutError("This screen layout has more "
                                                                                 "animation than the manager can handle.")):
            code, got = self.call("draw", {"theme": "THEME1", "asset": "Scorebar"})
        self.assertEqual(code, 400)
        self.assertTrue(got["error"].endswith("handle."))

    def test_style_save_warns_about_earlier_mods_on_the_same_file(self):
        other = Path(self._tmp.name) / "mods" / "Ticker Move"
        (other / "layouts").mkdir(parents=True)
        (other / "mod.json").write_text(json.dumps({"name": "Ticker Move"}), encoding="utf-8")
        (other / "layouts" / "t.json").write_text(json.dumps([{"file": THEME, "asset": "Scorebar", "x": 5}]),
                                                  encoding="utf-8")
        code, got = self.call("save", {"theme": "THEME1", "asset": "Scorebar", "state": self.state()})
        self.assertEqual(code, 200, got)
        self.assertEqual(got.get("warning"), "This replaces the game's whole scorebug file, so Ticker Move's "
                                             "scorebug changes won't show while this mod comes after it.")
        code, got = self.call("save", {"theme": "THEME1", "asset": "Scorebar",
                                       "state": {"pieces": [{"texture": "plate", "color": "#112233"}]}})
        self.assertNotIn("warning", got)     # a recipe without single-piece edits builds on top of the others

    def test_unreadable_other_mod_does_not_spoil_a_save(self):
        other = Path(self._tmp.name) / "mods" / "Locked"
        (other / "layouts").mkdir(parents=True)
        (other / "mod.json").write_text(json.dumps({"name": "Locked"}), encoding="utf-8")
        with mock.patch("app.layouts.recipe.files", side_effect=OSError("locked")):
            code, got = self.call("save", {"theme": "THEME1", "asset": "Scorebar", "state": self.state()})
        self.assertEqual(code, 200, got)
        self.assertNotIn("warning", got)


if __name__ == "__main__":
    unittest.main()
