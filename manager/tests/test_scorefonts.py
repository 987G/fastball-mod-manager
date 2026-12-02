"""Imported fonts through the SCOREBOARDS API (app/scorefonts.py, phase 7c) on a synthetic game: importing into the
Saving-to mod, refusals that change nothing, taking a font out, a design's own font saved and bundled with it."""
import base64
import json
import unittest
import urllib.error
import urllib.request
from pathlib import Path

from app import gamefiles, mods
from app.layouts import design as dz, fontsheet, recipe
from tests import test_scoredesigns
from tests.font_fixture import CHARS, SQUARE, fonts_nsw, make_ttf, stock_font
from tests.test_layouts_compile import DESIGN

ALL = {ch: (600, SQUARE) for ch in CHARS if ch != " "}
ALL[" "] = (300, [])
BOX = make_ttf(ALL, family="Box Sans")
WIDE = make_ttf({ch: (6000, [[(0, 0, True), (6000, 0, True), (6000, 700, True), (0, 700, True)]]) for ch in ALL},
                family="Huge")


def b64(data):
    return base64.b64encode(data).decode()


class FontsApiTest(unittest.TestCase):
    """DesignsApiTest's synthetic game plus a FONTS.NSW (its setUp and helpers, not its tests)."""
    call = test_scoredesigns.DesignsApiTest.call
    mods_now = test_scoredesigns.DesignsApiTest.mods_now

    def setUp(self):
        test_scoredesigns.DesignsApiTest.setUp(self)
        nsw = fonts_nsw([stock_font(pad=4), stock_font(pad=4, caps_only=True), stock_font(pad=0)])
        path = self.game / "game" / "romfs" / fontsheet.FONTS_NSW
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(nsw)
        with (self.game / "game" / "romfs_list.tsv").open("ab") as f:
            f.write(f"{len(nsw)}\t0\t/{fontsheet.FONTS_NSW}\r\n".encode())
        gamefiles.forget()

    def call_raw(self, path):
        try:
            with urllib.request.urlopen(self.base + "/api/create/scoreboards/" + path, timeout=60) as r:
                return r.status, r.read()
        except urllib.error.HTTPError as err:
            body = err.read()
            err.close()
            return err.code, body

    def mod_folder(self):
        return Path(self._tmp.name) / "mods" / self.mods_now()[0]

    def test_import_font_writes_entry(self):
        code, got = self.call("fonts?theme=THEME1")
        self.assertEqual(code, 200, got)
        self.assertEqual([f["font"] for f in got["fonts"]], [0, 1, 2])
        self.assertEqual(got["imported"], [])
        code, got = self.call("fonts/import", {"theme": "THEME1", "font": 1, "name": "Box Sans.ttf",
                                               "data": b64(BOX)})
        self.assertEqual(code, 200, got)
        self.assertEqual((got["font"], got["name"], got["family"]), (1, "Box Sans", "Box Sans"))
        self.assertGreater(got["room"], 0)
        folder = self.mod_folder()
        entries = json.loads((folder / "layouts" / "fonts.json").read_text(encoding="utf-8"))
        self.assertEqual(entries, [{"file": fontsheet.FONTS_NSW, "fonts": {"1": "Box Sans"}}])
        self.assertEqual((folder / "layouts" / "fonts" / "Box Sans.ttf").read_bytes(), BOX)
        mod = next(m for m in mods.load_all(self.settings) if m.id == folder.name)
        self.assertIsNone(mods.blocked_reason(mod))
        code, got = self.call("fonts?theme=THEME1")
        stamp = got["imported"][0].pop("stamp")
        self.assertTrue(stamp)
        self.assertEqual(got["imported"], [{"font": 1, "name": "Box Sans", "family": "Box Sans", "missing": False}])
        code, raw = self.call_raw("fonts/file?theme=THEME1&name=Box%20Sans")
        self.assertEqual((code, raw), (200, BOX))

    def test_import_refused_changes_nothing(self):
        bad = [{"theme": "THEME1", "font": 1, "name": "x.png", "data": b64(BOX)},
               {"theme": "THEME1", "font": 1, "name": "x.ttf", "data": b64(b"not a font")},
               {"theme": "THEME1", "font": 9, "name": "x.ttf", "data": b64(BOX)},
               {"theme": "THEME1", "font": "1", "name": "x.ttf", "data": b64(BOX)}]
        for body in bad:
            code, got = self.call("fonts/import", body)
            self.assertEqual(code, 400, (body["name"], got))
        self.assertEqual(self.mods_now(), [])
        self.assertEqual(self.call("fonts/import", {"theme": "THEME1", "font": 0, "name": "Huge.ttf",
                                                    "data": b64(WIDE)})[0], 200)
        before = sorted(p.relative_to(self.mod_folder()).as_posix() for p in self.mod_folder().rglob("*"))
        for n in (1, 2):
            if self.call("fonts/import", {"theme": "THEME1", "font": n, "name": f"Huge{n}.ttf",
                                          "data": b64(WIDE)})[0] != 200:
                break
        else:
            self.fail("three very wide fonts should not fit")
        code, got = self.call("fonts/import", {"theme": "THEME1", "font": 2, "name": "Huge9.ttf", "data": b64(WIDE)})
        self.assertEqual(code, 400)
        self.assertIn("don't all fit", got["error"])

    def test_remove_font(self):
        self.call("fonts/import", {"theme": "THEME1", "font": 1, "name": "Box Sans.ttf", "data": b64(BOX)})
        self.call("fonts/import", {"theme": "THEME1", "font": 2, "name": "Box Sans.ttf", "data": b64(BOX)})
        folder = self.mod_folder()
        code, got = self.call("fonts/remove", {"theme": "THEME1", "font": 1})
        self.assertEqual(code, 200, got)
        self.assertTrue((folder / "layouts" / "fonts" / "Box Sans.ttf").is_file())   # font 2 still uses it
        code, got = self.call("fonts/remove", {"theme": "THEME1", "font": 2})
        self.assertEqual(code, 200, got)
        self.assertFalse((folder / "layouts" / "fonts.json").exists())
        self.assertFalse((folder / "layouts" / "fonts" / "Box Sans.ttf").exists())
        self.assertEqual(self.call("fonts/remove", {"theme": "THEME1", "font": 2})[0], 400)

    def test_design_save_carries_font(self):
        code, got = self.call("design/font", {"design": DESIGN, "font": 1, "name": "Box Sans.otf", "data": b64(BOX)})
        self.assertEqual(code, 200, got)
        d = dict(DESIGN, fonts={"1": got["name"]})
        code, got = self.call("design/save", {"theme": "THEME1", "design": d})
        self.assertEqual(code, 200, got)
        folder = self.mod_folder()
        self.assertEqual((folder / "layouts" / "fonts" / "Box Sans.otf").read_bytes(), BOX)
        mod = next(m for m in mods.load_all(self.settings) if m.id == folder.name)
        self.assertIsNone(mods.blocked_reason(mod))
        code, got = self.call("design/bundle", {"design": d})
        design, files = dz.read_file(got["name"], base64.b64decode(got["data"]))
        self.assertEqual((design["fonts"], files["Box Sans.otf"]), ({"1": "Box Sans"}, BOX))
        missing = dict(DESIGN, fonts={"2": "Nowhere"})
        code, got = self.call("design/save", {"theme": "THEME1", "design": missing})
        self.assertEqual(code, 400)
        self.assertIn("Nowhere", got["error"])
        self.assertTrue(recipe.blocked(folder / "layouts") is None)

    # ---- fix wave ------------------------------------------------------------------------------------------------
    def entry_of(self, folder):
        return json.loads((folder / "layouts" / "fonts.json").read_text(encoding="utf-8"))[0]["fonts"]

    def test_same_file_name_two_fonts_keep_both(self):
        other = make_ttf(ALL, family="Other Sans")
        self.assertEqual(self.call("fonts/import", {"theme": "THEME1", "font": 1, "name": "font.ttf",
                                                    "data": b64(BOX)})[0], 200)
        code, got = self.call("fonts/import", {"theme": "THEME1", "font": 2, "name": "font.ttf", "data": b64(other)})
        self.assertEqual(code, 200, got)
        folder = self.mod_folder()
        names = self.entry_of(folder)
        self.assertNotEqual(names["1"], names["2"])
        self.assertEqual(recipe.find_font(folder / "layouts", names["1"]).read_bytes(), BOX)
        self.assertEqual(recipe.find_font(folder / "layouts", names["2"]).read_bytes(), other)
        # the same bytes again under that name: the file is shared, not copied
        self.call("fonts/import", {"theme": "THEME1", "font": 0, "name": "font.ttf", "data": b64(BOX)})
        self.assertEqual(self.entry_of(folder)["0"], names["1"])
        self.assertEqual(len(list((folder / "layouts" / "fonts").iterdir())), 2)

    def test_other_extension_same_name_resolves_to_new_file(self):
        other = make_ttf(ALL, family="Other Sans")
        self.call("fonts/import", {"theme": "THEME1", "font": 1, "name": "Foo.otf", "data": b64(BOX)})
        self.call("fonts/import", {"theme": "THEME1", "font": 2, "name": "Foo.ttf", "data": b64(other)})
        folder = self.mod_folder()
        names = self.entry_of(folder)
        self.assertEqual(recipe.find_font(folder / "layouts", names["2"]).read_bytes(), other)
        self.assertEqual(recipe.find_font(folder / "layouts", names["1"]).read_bytes(), BOX)

    def test_non_ascii_name_kept(self):
        code, got = self.call("fonts/import", {"theme": "THEME1", "font": 1, "name": "Шрифт.ttf", "data": b64(BOX)})
        self.assertEqual((code, got.get("name")), (200, "Шрифт"))

    def test_design_save_beside_import_of_same_name_keeps_both(self):
        other = make_ttf(ALL, family="Other Sans")
        self.call("fonts/import", {"theme": "THEME1", "font": 1, "name": "Box Sans.ttf", "data": b64(BOX)})
        code, got = self.call("design/font", {"design": DESIGN, "font": 2, "name": "Box Sans.ttf", "data": b64(other)})
        self.assertEqual(code, 200, got)
        code, got = self.call("design/save", {"theme": "THEME1", "design": dict(DESIGN, fonts={"2": got["name"]})})
        self.assertEqual(code, 200, got)
        folder = self.mod_folder()
        mod = next(m for m in mods.load_all(self.settings) if m.id == folder.name)
        from app import layer
        parts = {json.loads(p.detail)["font"]: p.source.read_bytes() for _r, p in layer.font_parts(mod)}
        self.assertEqual((parts[1], parts[2]), (BOX, other))

    def test_mtsm_style_design_font_path(self):
        import io
        import zipfile
        d = dict(DESIGN, fonts={"1": "fonts/My Font.ttf"})
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as z:
            z.writestr("design.json", json.dumps(d))
            z.writestr("fonts/My Font.ttf", BOX)
        code, got = self.call("design/open", {"name": "x.mtsbug", "data": b64(buf.getvalue())})
        self.assertEqual(code, 200, got)
        code, got = self.call("design/save", {"theme": "THEME1", "design": got["design"]})
        self.assertEqual(code, 200, got)
        folder = self.mod_folder()
        mod = next(m for m in mods.load_all(self.settings) if m.id == folder.name)
        self.assertIsNone(mods.blocked_reason(mod))
        from app import layer
        parts = layer.font_parts(mod)
        self.assertEqual({p.source.read_bytes() for _r, p in parts}, {BOX})

    def test_mtsm_design_font_in_bundle_subfolder(self):
        import io
        import zipfile
        d = dict(DESIGN, fonts={"1": "assets/type/My Font.ttf"})
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as z:
            z.writestr("Pack/design.json", json.dumps(d))
            z.writestr("Pack/assets/type/My Font.ttf", BOX)
        code, got = self.call("design/open", {"name": "x.mtsbug", "data": b64(buf.getvalue())})
        self.assertEqual(code, 200, got)
        code, got = self.call("design/save", {"theme": "THEME1", "design": got["design"]})
        self.assertEqual(code, 200, got)
        mod = next(m for m in mods.load_all(self.settings) if m.id == self.mod_folder().name)
        self.assertIsNone(mods.blocked_reason(mod))
        from app import layer
        self.assertEqual({p.source.read_bytes() for _r, p in layer.font_parts(mod)}, {BOX})

    def test_room_counts_other_switched_on_mods(self):
        code, got = self.call("fonts/import", {"theme": "THEME1", "font": 0, "name": "Box.ttf", "data": b64(BOX)})
        alone = got["room"]
        other = Path(self._tmp.name) / "mods" / "Other Fonts"
        (other / "layouts" / "fonts").mkdir(parents=True)
        (other / "mod.json").write_text(json.dumps({"name": "Other Fonts"}), encoding="utf-8")
        (other / "layouts" / "fonts" / "Huge.ttf").write_bytes(WIDE)
        (other / "layouts" / "fonts.json").write_text(json.dumps(
            [{"file": fontsheet.FONTS_NSW, "fonts": {"1": "Huge"}}]), encoding="utf-8")
        self.app._switch_on(["Other Fonts"])
        code, got = self.call("fonts/import", {"theme": "THEME1", "font": 0, "name": "Box.ttf", "data": b64(BOX)})
        self.assertEqual(code, 200, got)
        self.assertLess(got["room"], alone)

    def test_design_font_without_the_game_letters_refused(self):
        odd = make_ttf({"ж": (600, SQUARE)}, family="Odd")
        code, got = self.call("design/font", {"design": DESIGN, "font": 1, "name": "Odd.ttf", "data": b64(odd)})
        self.assertEqual(code, 400)
        self.assertIn("none of the letters", got["error"])

    def test_listing_stamps_change_on_reimport(self):
        self.call("fonts/import", {"theme": "THEME1", "font": 1, "name": "Box Sans.ttf", "data": b64(BOX)})
        first = self.call("fonts?theme=THEME1")[1]["imported"][0]["stamp"]
        self.call("fonts/import", {"theme": "THEME1", "font": 1, "name": "Box Sans.ttf",
                                   "data": b64(make_ttf(ALL, family="Box Sans", cap=650))})
        second = self.call("fonts?theme=THEME1")[1]["imported"][0]["stamp"]
        self.assertNotEqual(first, second)
