"""Designs, boards and packages through the SCOREBOARDS API (app/scoredesigns.py, phase 7b) on a synthetic game."""
import base64
import dataclasses
import json
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

from app import config, gamefiles, mods, server
from app.layouts import assh, design as dz, recipe
from tests.layout_fixture import make_lang
from tests.test_gamefiles import make_game
from tests.test_layouts_compile import DESIGN, WORDS, theme
from tests.test_layouts_palette import board
from tests import test_scoreboards
from tests.test_scoreboards import BUILD_STATE

THEME = "NSW/UI/GAME/THEME1.NSW"
BOARD = "NSW/STADIUMS/HOU/SCOREBOARD/HOU.NSW"


class DesignsApiTest(unittest.TestCase):
    call = test_scoreboards.ScoreboardsApiTest.call

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        root = Path(self._tmp.name)
        self.original = theme()
        self.game = make_game(root, {THEME: self.original, "NSW/UI/GAME/THEME1.LANG_EN": make_lang({}, {}),
                                     BOARD: board(), "NSW/STADIUMS/HOU/SCOREBOARD/HOU.LANG_EN": make_lang({}, {}),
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
                  mock.patch("app.config.drive_candidates", return_value=[]),
                  mock.patch("app.scoreboards._words", return_value=WORDS)):
            p.start()
            self.addCleanup(p.stop)
        self.app = server.App(self.settings, root / "state" / "settings.json", web=web)
        self.httpd = server.make_server(self.app, 0)
        self.base = f"http://127.0.0.1:{self.httpd.server_address[1]}"
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        self.addCleanup(self.httpd.server_close)
        self.addCleanup(self.httpd.shutdown)

    def mods_now(self):
        return sorted(p.name for p in (Path(self._tmp.name) / "mods").iterdir())

    def test_screens_lists_boards_and_pres(self):
        code, got = self.call("screens")
        self.assertEqual(code, 200)
        self.assertEqual(got["parks"], [{"park": "HOU", "club": "hou",
                                         "files": [{"id": "BOARD:HOU/HOU", "name": "HOU"}]}])
        self.assertEqual([b["ok"] for b in got["broadcast"]], [False] * 5)
        code, got = self.call("theme?theme=" + "BOARD:HOU/HOU")
        self.assertEqual([o["name"] for o in got["overlays"]], ["HOU_Jumbotron", "HOU_LineUp"])
        self.assertEqual(self.call("theme?theme=BOARD:../X")[0], 400)
        code, got = self.call("design/starters")
        self.assertEqual([d["name"] for d in got["designs"]], list(dz.STARTERS))
        self.assertTrue(any(d["query"] == "SCORER OUTS" for d in got["data"]))

    def test_design_draw_route(self):
        code, got = self.call("design/draw", {"theme": "THEME1", "design": DESIGN,
                                              "game": {"away": {"abbr": "SD"}, "away_score": 4}})
        self.assertEqual(code, 200, got)
        keys = got["design_pieces"]
        texts = [n["text"] for n in got["nodes"] if n["key"] in keys and n["kind"] == "text"]
        self.assertEqual(texts[:2], ["SD", "4"])
        self.assertIn([5], keys.values())
        code, got = self.call("design/draw", {"theme": "THEME1", "design": dict(DESIGN, pieces=[{"glow": 1}])})
        self.assertEqual(code, 400)
        self.assertIn("Piece 1", got["error"])

    def test_save_design_into_mod(self):
        code, got = self.call("design/save", {"theme": "THEME1", "design": DESIGN})
        self.assertEqual(code, 200, got)
        folder = Path(self._tmp.name) / "mods" / got["mod_id"]
        entries = json.loads((folder / "layouts" / "design-theme1.json").read_text(encoding="utf-8"))
        self.assertEqual(recipe.kind(entries[0]), "design")
        self.assertEqual(json.loads((folder / "designs" / "SMM_Test.json").read_text(encoding="utf-8")), DESIGN)
        self.assertIsNone(mods.blocked_reason(next(m for m in mods.load_all(self.settings)
                                                   if m.id == got["mod_id"])))
        b = recipe.Build(self.original, self.original, THEME)
        b.apply(entries[0], "x")
        self.assertIsNotNone(assh.Layout(b.bytes()).find("SMM_Test"))

    def test_save_design_refused_changes_nothing(self):
        for bad in (dict(DESIGN, fonts={"25": "Mine"}), dict(DESIGN, pieces=[{"text": "^d0^", "data": ["NOPE X"]}]),
                    dict(DESIGN, pieces=[{"image": "mine.png"}])):
            code, got = self.call("design/save", {"theme": "THEME1", "design": bad})
            self.assertEqual(code, 400, got)
        self.assertEqual(self.mods_now(), [])

    def test_open_and_bundle_design(self):
        data = base64.b64encode(dz.bundle(DESIGN, {})).decode()
        code, got = self.call("design/open", {"name": "x.mtsbug", "data": data})
        self.assertEqual((code, got["design"]), (200, DESIGN))
        code, got = self.call("design/bundle", {"design": DESIGN})
        self.assertEqual(dz.read_file(got["name"], base64.b64decode(got["data"]))[0], DESIGN)
        code, got = self.call("design/open", {"name": "x.json", "data": base64.b64encode(b"{bad").decode()})
        self.assertEqual(code, 400)

    def test_match_every_park_mod(self):
        code, got = self.call("boards/colours", {"park": "HOU"})
        self.assertEqual(got["colours"][0]["colour"], "#101418")
        code, got = self.call("boards/match", {"park": "all", "source": {"design": DESIGN}, "keep": True})
        self.assertEqual(code, 200, got)
        folder = Path(self._tmp.name) / "mods" / got["mod_id"]
        items = json.loads((folder / "layouts" / "board-hou.json").read_text(encoding="utf-8"))
        self.assertEqual({e["asset"] for e in items}, {"HOU_Jumbotron", "HOU_LineUp"})
        froms = {r["from"] for e in items for r in e["colours"]}
        self.assertNotIn("#002d62", froms)        # the Astros' navy is kept
        self.assertIn("#101418", froms)
        for e in items:
            self.assertIsNone(recipe.problem(e))
        code, got = self.call("boards/recolour", {"park": "HOU", "from": "#0c0c0c", "to": "#223344"})
        items = json.loads((folder / "layouts" / "board-hou.json").read_text(encoding="utf-8"))
        self.assertIn({"from": "#101418", "to": "#223344"}, items[0]["colours"])
        code, got = self.call("boards/clear", {"park": "HOU"})
        self.assertEqual(code, 200, got)
        self.assertFalse((folder / "layouts" / "board-hou.json").exists())
        self.assertEqual(self.call("boards/match", {"park": "NOPE", "source": {"design": DESIGN}})[0], 400)

    def test_package_makes_one_mod(self):
        code, got = self.call("package", {"theme": "THEME1", "design": DESIGN, "name": "Night"})
        self.assertEqual(code, 200, got)
        self.assertEqual(self.mods_now(), ["Scorebug Package - Night"])
        folder = Path(self._tmp.name) / "mods" / "Scorebug Package - Night"
        self.assertTrue((folder / "layouts" / "design.json").is_file())
        self.assertTrue((folder / "layouts" / "board-hou.json").is_file())
        self.assertTrue((folder / "designs" / "SMM_Test.json").is_file())
        self.assertIn("broadcast", " ".join(got["notes"]))      # the synthetic game has no broadcast pack
        mod = next(m for m in mods.load_all(self.settings) if m.id == got["mod_id"])
        self.assertIsNone(mods.blocked_reason(mod))
        code, got = self.call("package", {"theme": "THEME1", "design": DESIGN, "name": "Night"})
        self.assertEqual(code, 400)
        self.assertEqual(self.call("package", {"theme": "BOARD:HOU/HOU", "design": DESIGN, "name": "x"})[0], 400)
        self.assertEqual(self.mods_now(), ["Scorebug Package - Night"])


    # ---- phase 7b review fixes -----------------------------------------------------------------------------------
    def folder_of(self, got):
        return Path(self._tmp.name) / "mods" / got["mod_id"]

    def test_two_designs_on_one_screen_both_kept(self):
        """I2: a design for another screen of the same file (the two cards of a broadcast pack) gets a recipe file
        of its own, so saving one doesn't replace the other."""
        from app import scoredesigns
        folder = Path(self._tmp.name) / "cards"
        for replaces in ("PresIntroStartingLineup", "PresFSDueUp"):
            d = dict(DESIGN, name="SMM_" + replaces, replaces=replaces)
            scoredesigns.save_design(self.settings, folder, "PRESOSDS1", {"file": THEME, "design": d}, {}, folder)
        files = sorted(p.name for p in (folder / "layouts").glob("design-*.json"))
        self.assertEqual(files, ["design-presosds1-presfsdueup.json", "design-presosds1-presintrostartinglineup.json"])

    def test_style_and_design_in_one_mod_refused(self):
        """I3: a saved whole-file style and a design on the same file never share a mod (the style would undo
        the design); either save is refused with a sentence and nothing is written."""
        code, got = self.call("design/save", {"theme": "THEME1", "design": DESIGN})
        folder = self.folder_of(got)
        before = sorted(p.name for p in (folder / "layouts").iterdir())
        lay = assh.Layout(self.original)
        a = lay.find("Scorebar")
        node = [n for n in lay.nodes(a) if n.kind == 0x18][0].off - a.body
        code, got = self.call("save", {"theme": "THEME1", "asset": "Scorebar",
                                       "state": {"nodes": [{"asset": f"{a.hash:08x}", "node": node, "hide": True}]}})
        self.assertEqual(code, 400, got)
        self.assertIn("design", got["error"])
        self.assertEqual(sorted(p.name for p in (folder / "layouts").iterdir()), before)

    def test_missing_picture_refused_and_old_ones_removed(self):
        """m1: a picture missing from the design's folder refuses the save; m9: pictures an earlier save put in the
        mod and the design no longer uses are taken out."""
        d = dict(DESIGN, pieces=[{"image": "plate.png", "at": [0, 0, 10, 10]}])
        with mock.patch("app.scoredesigns._pictures", return_value={"plate.png": "stock_logo"}):
            code, got = self.call("design/save", {"theme": "THEME1", "design": d})
            self.assertEqual(code, 400, got)
            self.assertIn("plate.png", got["error"])
            self.assertEqual(self.mods_now(), [])
            from app.tex import png as pngmod
            made = Path(self._tmp.name) / "made.png"
            pngmod.write(made, 2, 2, bytes([200, 10, 10, 255] * 4))
            self.call("design/picture", {"design": d, "name": "plate.png",
                                         "data": base64.b64encode(made.read_bytes()).decode()})
            code, got = self.call("design/save", {"theme": "THEME1", "design": d})
            self.assertEqual(code, 200, got)
        pack = self.folder_of(got) / "textures" / "NSW/UI/GAME/THEME1.TEX"
        self.assertTrue((pack / "stock_logo.png").is_file())
        code, got = self.call("design/save", {"theme": "THEME1", "design": DESIGN})
        self.assertFalse((pack / "stock_logo.png").exists())

    def test_recolour_after_a_match_changes_it(self):
        """I8: after a match, clicking a board colour changes what that colour became; a colour goes only onto
        screens that paint it."""
        code, got = self.call("boards/match", {"park": "HOU", "source": {"design": DESIGN}, "keep": False})
        folder = self.folder_of(got)
        items = json.loads((folder / "layouts" / "board-hou.json").read_text(encoding="utf-8"))
        became = {r["from"]: r["to"] for r in items[0]["colours"]}["#101418"]
        code, got = self.call("boards/colours", {"park": "HOU"})
        self.assertIn(became, [c["colour"] for c in got["colours"]])     # the chips show the board as it is now
        self.call("boards/recolour", {"park": "HOU", "from": became, "to": "#00ff00"})
        items = json.loads((folder / "layouts" / "board-hou.json").read_text(encoding="utf-8"))
        for e in items:
            rules = {r["from"]: r["to"] for r in e["colours"]}
            if "#101418" in rules:
                self.assertEqual(rules["#101418"], "#00ff00")
        self.call("boards/clear", {"park": "HOU"})
        self.call("boards/recolour", {"park": "HOU", "from": "#7f8890", "to": "#123456"})   # only the panel paints it
        items = json.loads((folder / "layouts" / "board-hou.json").read_text(encoding="utf-8"))
        self.assertEqual([e["asset"] for e in items], ["HOU_Jumbotron"])

    def test_unknown_texture_name_refused(self):
        """m5: a picture named by a texture the theme's pack doesn't have is refused when the pack can be read."""
        d = dict(DESIGN, pieces=[{"image": "no_such_texture", "at": [0, 0, 10, 10]}])
        theme_pack = lambda settings, rel: ({assh.name_hash("plate"): {"name": "plate"}}   # noqa: E731
                                            if rel.endswith("THEME1.TEX") else {})
        with mock.patch("app.scoreboards._pack_table", side_effect=theme_pack):
            code, got = self.call("design/draw", {"theme": "THEME1", "design": d})
        self.assertEqual(code, 400, got)
        self.assertIn("no_such_texture", got["error"])

    def test_match_every_park_checks_all_before_writing(self):
        """m7: one park's colours that can't be saved refuse the whole match before any park's file changes."""
        from app import scoredesigns
        code, got = self.call("boards/match", {"park": "HOU", "source": {"design": DESIGN}})
        path = self.folder_of(got) / "layouts" / "board-hou.json"
        before = path.read_bytes()
        two = [{"park": "HOU", "club": "hou", "files": [{"id": "BOARD:HOU/HOU", "name": "HOU"}]},
               {"park": "ZZZ", "club": "zzz", "files": [{"id": "BOARD:HOU/HOU", "name": "HOU"}]}]
        good = [{"file": BOARD, "asset": "HOU_Jumbotron", "colours": [{"from": "#101418", "to": "#00ff00"}]}]
        bad = [{"file": BOARD, "asset": "HOU_Jumbotron", "colours": [{"from": "not a colour"}]}]
        with mock.patch.object(scoredesigns, "parks", return_value=two), \
                mock.patch.object(scoredesigns, "match_park", side_effect=lambda s, p, *a: good if p == "HOU" else bad):
            code, got = self.call("boards/match", {"park": "all", "source": {"design": DESIGN}})
        self.assertEqual(code, 400, got)
        self.assertEqual(path.read_bytes(), before)

    def test_picture_room_skips_names_other_packs_have(self):
        """N3 (seen in a game): the game finds a texture by its name in whatever pack is loaded, so a texture whose
        name another pack also has (a broadcast pack's copy of a logo) is no room for a picture of the design's own."""
        from app import scoredesigns
        lay = assh.Layout(self.original)
        d = dict(DESIGN, pieces=[{"image": "own.png", "at": [0, 0, 10, 10]}])
        stock = {"name": "stock_logo", "index": 0, "width": 64, "height": 64, "drawable": True, "alpha": 1.0}
        plate = {"name": "plate_tex", "index": 1, "width": 32, "height": 32, "drawable": True, "alpha": 1.0}

        def tables(settings, rel):
            if rel.endswith("THEME1.TEX"):
                return {assh.name_hash("stock_logo"): stock, assh.name_hash("plate_tex"): plate}
            return {assh.name_hash("stock_logo"): dict(stock)} if rel.endswith("PRESOSDS1.TEX") else {}
        with mock.patch("app.scoreboards._pack_table", side_effect=tables), \
                mock.patch("app.layouts.compile.free_textures",
                           return_value=[assh.name_hash("stock_logo"), assh.name_hash("plate_tex")]), \
                mock.patch.object(scoredesigns, "shared_counts",
                                  return_value={assh.name_hash("stock_logo"): 2, assh.name_hash("plate_tex"): 1}):
            got = scoredesigns._pictures(self.settings, THEME, lay, d)
        self.assertEqual(got, {"own.png": "plate_tex"})

    def test_own_picture_brings_its_own_alpha(self):
        """N3 (seen in a game): an opaque picture kept the clear alpha of the corner texture it rode in and showed
        nothing; the copy in the mod carries an alpha of its own, so the texture layer uses it."""
        from app import scoredesigns
        from app.tex import png
        folder = Path(self._tmp.name)
        png.write(folder / "solid.png", 2, 2, bytes([10, 20, 30, 255] * 4))
        scoredesigns.own_alpha(folder / "solid.png", folder / "out.png")
        _w, _h, rgba = png.read(folder / "out.png")
        alphas = bytes(rgba)[3::4]
        self.assertLess(min(alphas), 255)
        self.assertEqual(bytes(rgba)[:3], bytes([10, 20, 30]))
        png.write(folder / "clear.png", 2, 2, bytes([1, 2, 3, 0] * 4))
        scoredesigns.own_alpha(folder / "clear.png", folder / "out2.png")
        self.assertEqual(bytes(png.read(folder / "out2.png")[2]), bytes([1, 2, 3, 0] * 4))   # left as it was

    # ---- fix round 3 ---------------------------------------------------------------------------------------------
    def test_shared_names_read_once(self):
        """R1: the names other packs share are read once per install, in a cache of their own: a second redraw reads
        no texture tables and leaves the screen's own cache alone; park board packs count too."""
        from app import scoredesigns, scoreboards
        from app.tex import tx12
        scoredesigns.forget_shared()
        lay = assh.Layout(self.original)
        d = dict(DESIGN, pieces=[{"image": "own.png", "at": [0, 0, 10, 10]}])
        stock = {"name": "stock_logo", "index": 0, "width": 64, "height": 64, "drawable": True}
        plate = {"name": "plate_tex", "index": 1, "width": 32, "height": 32, "drawable": True}
        theme_pack = lambda settings, rel: ({assh.name_hash("stock_logo"): stock,          # noqa: E731
                                             assh.name_hash("plate_tex"): plate} if rel.endswith("THEME1.TEX") else {})
        entry = lambda name: mock.Mock(name=name)                                         # noqa: E731
        packs = {"NSW/UI/GAME/THEME1.TEX": ["stock_logo", "plate_tex"],
                 "NSW/STADIUMS/HOU/SCOREBOARD/HOU.TEX": ["stock_logo"]}
        reads = []

        def table(path):
            reads.append(str(path))
            for rel, names in packs.items():
                if str(path).replace("\\", "/").upper().endswith(rel):
                    out = []
                    for n in names:
                        e = mock.Mock()
                        e.name = n
                        out.append(e)
                    return out
            return []
        with mock.patch("app.scoreboards._pack_table", side_effect=theme_pack), \
                mock.patch("app.layouts.compile.free_textures",
                           return_value=[assh.name_hash("stock_logo"), assh.name_hash("plate_tex")]), \
                mock.patch.object(scoredesigns, "_screen_packs", return_value=list(packs)), \
                mock.patch.object(scoredesigns, "_pack_path", side_effect=lambda s, rel: Path(rel)), \
                mock.patch.object(tx12, "read_table", side_effect=table):
            first = scoredesigns._pictures(self.settings, THEME, lay, d)
            self.assertEqual(first, {"own.png": "plate_tex"})     # the park's pack has stock_logo too
            self.assertTrue(reads)
            scoreboards._CACHE[("keep", 1, 2, "x")] = "kept"
            reads.clear()
            again = scoredesigns._pictures(self.settings, THEME, lay, d)
        self.assertEqual(again, first)
        self.assertEqual(reads, [])
        self.assertEqual(scoreboards._CACHE.get(("keep", 1, 2, "x")), "kept")

    def test_picture_that_cant_be_read_refused(self):
        """A picture the manager can't decode refuses the save with a sentence and writes nothing."""
        d = dict(DESIGN, pieces=[{"image": "bad.png", "at": [0, 0, 10, 10]}])
        self.call("design/picture", {"design": d, "name": "bad.png",
                                     "data": base64.b64encode(b"\x89PNG\r\n\x1a\n broken").decode()})
        with mock.patch("app.scoredesigns._pictures", return_value={"bad.png": "stock_logo"}):
            code, got = self.call("design/save", {"theme": "THEME1", "design": d})
        self.assertEqual(code, 400, got)
        self.assertIn("bad.png", got["error"])
        self.assertEqual(self.mods_now(), [])

    # ---- fix round 4 ---------------------------------------------------------------------------------------------
    def test_shared_names_cache_checks_two_stamps(self):
        """R2: a redraw checks the cache by the file list's and the layer record's stamps only: no layer record
        read and no per-pack work, even with a large layer record (real path lookups, nothing mocked but a count)."""
        import json as js
        import time
        from app import layer, scoredesigns
        scoredesigns.forget_shared()
        folder = layer._layer_folder(self.settings)
        folder.mkdir(parents=True, exist_ok=True)
        record = {f"NSW/UI/X{i}.TEX": {"path": f"NSW/UI/X{i}.TEX", "original": "x"} for i in range(300)}
        (folder / layer.LAYER_RECORD).write_text(js.dumps({"files": record}), encoding="utf-8")
        many = [THEME] * 300                                  # 300 packs to look up, each a real path lookup
        reads = []
        real = layer._read_layer
        with mock.patch.object(scoredesigns, "_screen_packs", return_value=many):
            scoredesigns.shared_counts(self.settings)        # the first read builds the counts
            with mock.patch.object(layer, "_read_layer", side_effect=lambda s: reads.append(1) or real(s)):
                start = time.perf_counter()
                scoredesigns.shared_counts(self.settings)
                took = time.perf_counter() - start
        self.assertEqual(reads, [])
        self.assertLess(took, 0.05)
