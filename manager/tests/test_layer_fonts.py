"""Imported fonts in the game-file layer (phase 7c): a mod's fonts entry (or a design's "fonts") and its font file
build FONTS.NSW's letter table and FONTS.TEX's sheet at Play; both come back when the mod is switched off; a missing
file blocks the mod; fonts that don't fit refuse Play before anything changes. Synthetic fonts and font files only."""
import importlib.util
import json
import unittest

from app import launcher, layer, mods, packs
from app.layouts import fontsheet, recipe
from app.tex import tx12
from tests.fixtures import PackFixture
from tests.font_fixture import CHARS, SQUARE, fonts_nsw, make_ttf, stock_font
from tests.test_layouts_compile import DESIGN
from tests.test_tex_tx12 import make_pack, spec, stored

HAVE_NUMPY = importlib.util.find_spec("numpy") is not None
NSW, TEX = fontsheet.FONTS_NSW, fontsheet.FONTS_TEX
THEME = "NSW/UI/GAME/THEME1.NSW"
ALL = {ch: (600, SQUARE) for ch in CHARS if ch != " "}
ALL[" "] = (300, [])
BOX = make_ttf(ALL, family="Box Sans")
NARROW_BOX = [[(50, 0, True), (250, 0, True), (250, 700, True), (50, 700, True)]]
WIDE_BOX = [[(0, 0, True), (6000, 0, True), (6000, 700, True), (0, 700, True)]]
TALL = make_ttf({ch: (300, NARROW_BOX) for ch in ALL}, family="Tall Sans")     # narrow letters


def font_entry(fonts):
    return [{"file": NSW, "fonts": fonts}]


class FontRecipe(unittest.TestCase):
    def test_fonts_entry_kind(self):
        self.assertEqual(recipe.kind({"file": NSW, "fonts": {"25": "Box Sans"}}), "fonts")
        for bad in ({"file": NSW, "fonts": {"40": "Box"}}, {"file": NSW, "fonts": {"x": "Box"}},
                    {"file": NSW, "fonts": {"2": ""}}, {"file": NSW, "fonts": {"2": "../Box"}},
                    {"file": NSW, "fonts": {}}, {"file": NSW, "fonts": {"2": "Box"}, "asset": "x"},
                    {"file": THEME, "fonts": {"2": "Box"}}):
            self.assertIsNone(recipe.kind(bad), bad)
            self.assertTrue(recipe.problem(bad))
        self.assertEqual(recipe.describe({"file": NSW, "fonts": {"3": "Box"}}), ["game font 3: Box"])

    def test_odd_digits_refused_not_raised(self):
        import tempfile
        from pathlib import Path
        from app.layouts import compile as cp
        for key in ("²", "٣", "-1", "1²", " 1", "007"):
            entry = {"file": NSW, "fonts": {key: "Box"}}
            self.assertIsNone(recipe.kind(entry), key)
            self.assertEqual(recipe.font_names(entry), {})
            with tempfile.TemporaryDirectory() as tmp:
                (Path(tmp) / "f.json").write_text(json.dumps([entry]), encoding="utf-8")
                self.assertEqual(recipe.blocked(Path(tmp)), recipe.BAD_FONTS)
            with self.assertRaises(cp.CompileError):
                cp.check(dict(DESIGN, fonts={key: "Box"}))
            if key != "007":
                from app.layouts import design as dz
                with self.assertRaises(dz.DesignError):
                    dz.check(dict(DESIGN, fonts={key: "Box"}))


class FontLayer(PackFixture):
    def setUp(self):
        super().setUp()
        self.nsw = fonts_nsw([stock_font(pad=4), stock_font(pad=4, caps_only=True), stock_font(pad=0)])
        files = {NSW: self.nsw}
        if HAVE_NUMPY:
            size = tx12.mip_size(0x16, 4096, 4096)
            files[TEX] = make_pack(self.romfs / "x.tmp", [spec("english", 0x16, 4096, 4096, 1,
                                                                [(0, 1, stored(bytes(size)))])])
            (self.romfs / "x.tmp").unlink()
        for rel, data in files.items():
            (self.romfs / rel).parent.mkdir(parents=True, exist_ok=True)
            (self.romfs / rel).write_bytes(data)
            with self.tsv.open("ab") as f:
                f.write(f"{len(data)}\t999\t/{rel}\r\n".encode())
        packs.forget_hashes()

    def font_mod(self, folder, entries, fonts: dict, name=None):
        files = {"fonts.json": json.dumps(entries).encode()}
        files.update({f"fonts/{n}": data for n, data in fonts.items()})
        return self.pack(folder, files, {"name": name or folder}, sub="layouts")

    def wanted(self, *ids):
        by_id = {m.id: m for m in self.all_mods()}
        return [by_id[i] for i in ids]

    def test_missing_font_file_blocks_mod(self):
        self.font_mod("f", font_entry({"0": "Box Sans"}), {})
        self.assertIn("Box Sans", mods.blocked_reason(self.mod("f")))
        self.font_mod("g", font_entry({"0": "Box Sans"}), {"Box Sans.ttf": BOX})
        self.assertIsNone(mods.blocked_reason(self.mod("g")))
        self.font_mod("h", font_entry({"0": "Box Sans"}), {"whatever.ttf": BOX})   # found by its family name
        self.assertIsNone(mods.blocked_reason(self.mod("h")))

    def test_design_fonts_need_file(self):
        d = dict(DESIGN, fonts={"1": "Box Sans"})
        self.pack("d", {"d.json": json.dumps([{"file": THEME, "design": d}]).encode()}, {"name": "d"},
                  sub="layouts")
        self.assertIn("Box Sans", mods.blocked_reason(self.mod("d")))
        self.pack("e", {"d.json": json.dumps([{"file": THEME, "design": d}]).encode(), "fonts/Box Sans.otf": BOX},
                  {"name": "e"}, sub="layouts")
        self.assertIsNone(mods.blocked_reason(self.mod("e")))
        parts = layer.font_parts(self.mod("e"))
        self.assertEqual(sorted(rel for rel, _p in parts), [NSW, TEX])
        self.assertTrue(all(p.kind == "font" and json.loads(p.detail) == {"font": 1, "name": "Box Sans"}
                            for _r, p in parts))

    def test_fonts_entry_makes_no_layout_part(self):
        self.font_mod("f", font_entry({"0": "Box Sans"}), {"Box Sans.ttf": BOX})
        self.assertEqual(layer.layout_parts(self.mod("f")), [])

    def test_later_mod_wins_font(self):
        self.font_mod("a", font_entry({"0": "Box Sans"}), {"Box Sans.ttf": BOX})
        self.font_mod("b", font_entry({"0": "Tall Sans", "2": "Tall Sans"}), {"Tall Sans.ttf": TALL})
        plan = layer.targets(self.wanted("a", "b"))
        nsw = next(t for t in plan.values() if t.rel.upper() == NSW)
        built = fontsheet.read(layer.build(nsw, self.nsw))
        tall = built.fonts[0].glyph("H")
        self.assertEqual(tall.h, 58 + 8)                                  # the H keeps the game font's height
        self.assertLess(tall.w, 40)                                       # Tall Sans: narrow for its H
        self.assertEqual(built.fonts[2].glyph("H").w, tall.w - 8)         # padding 0 there
        self.assertEqual(layer.wins(plan), {"b": {"a": 1}})
        self.assertEqual(layer.font_changes(self.settings, nsw, "a"),
                         [{"name": "game font 0", "note": "Box Sans, replaced by a later mod"}])
        self.assertEqual(layer.font_changes(self.settings, nsw, "b"),
                         [{"name": "game font 0", "note": "Tall Sans"}, {"name": "game font 2", "note": "Tall Sans"}])

    def test_show_changes_rows(self):
        from pathlib import Path
        from app import server
        self.font_mod("a", font_entry({"0": "Box Sans"}), {"Box Sans.ttf": BOX}, name="Box")
        web = Path(self._tmp.name) / "web"
        web.mkdir(exist_ok=True)
        app = server.App(self.settings, self.settings.state / "settings.json", web=web)
        files = app.mod_changes({"id": ["a"]})["files"]
        self.assertEqual(files, [{"path": NSW, "kind": "layout", "merged": False, "wins_over": [], "loses_to": [],
                                  "changes": [{"name": "game font 0", "note": "Box Sans"}]}])

    def test_font_input_hash_changes_with_file(self):
        folder = self.font_mod("a", font_entry({"0": "Box Sans"}), {"Box Sans.ttf": BOX})
        t = next(t for t in layer.targets(self.wanted("a")).values() if t.rel.upper() == NSW)
        before = layer.input_hash(t)
        (folder / "layouts" / "fonts" / "Box Sans.ttf").write_bytes(TALL)
        packs.forget_hashes()
        t = next(t for t in layer.targets(self.wanted("a")).values() if t.rel.upper() == NSW)
        self.assertNotEqual(layer.input_hash(t), before)

    def test_too_many_fonts_refused_at_check(self):
        big = make_ttf({ch: (6000, WIDE_BOX) for ch in ALL}, family="Huge")   # letters 9 times wider than tall
        self.font_mod("a", font_entry({"0": "Huge", "1": "Huge", "2": "Huge"}), {"Huge.ttf": big}, name="Huge Fonts")
        before = self.snapshot()
        with self.assertRaisesRegex(layer.LayerError, "Huge Fonts") as ctx:
            layer.check_font_plan(self.settings, self.wanted("a"))
        self.assertIn("don't all fit", str(ctx.exception))
        self.assertIn("don't all fit", launcher.files_block({"a"}, self.all_mods(), self.settings))
        self.assertEqual(self.snapshot(), before)

    def test_unreadable_font_refused_at_check(self):
        self.font_mod("a", font_entry({"0": "Box Sans"}), {"Box Sans.ttf": b"not a font at all"}, name="Bad")
        with self.assertRaisesRegex(layer.LayerError, "Bad"):
            layer.check_font_plan(self.settings, self.wanted("a"))

    @unittest.skipUnless(HAVE_NUMPY, "the texture worker needs numpy")
    def test_layer_builds_font_files(self):
        self.font_mod("a", font_entry({"0": "Box Sans"}), {"Box Sans.ttf": BOX}, name="Box")
        tex_before = (self.romfs / TEX).read_bytes()
        layer.sync(self.settings, self.wanted("a"), lambda line: None)
        table = fontsheet.read((self.romfs / NSW).read_bytes())
        h = table.fonts[0].glyph("H")
        self.assertGreaterEqual(h.y, fontsheet.FREE_TOP)
        self.assertEqual(table.fonts[1], fontsheet.read(self.nsw).fonts[1])
        pack = tx12.Pack.read(self.romfs / TEX)
        from app.tex import pixels
        e = pack.find("english")[0]
        pic = pixels.decode(e.fmt, e.width, e.height, pack.unpacked(e))
        self.assertGreater(int(pic[h.y + h.h // 2, h.x + h.w // 2 - 1, 3]), 200)   # the letter is drawn
        self.assertEqual(int(pic[100, 100, 3]), 0)                                  # the game's rows untouched
        layer.sync(self.settings, [], lambda line: None)
        self.assertEqual((self.romfs / NSW).read_bytes(), self.nsw)
        self.assertEqual((self.romfs / TEX).read_bytes(), tex_before)
        self.assertEqual(layer._read_layer(self.settings), {})                      # no record left
        self.assertFalse(layer._layer_folder(self.settings).exists())

    def test_whole_file_font_table_with_letters_in_free_rows_refused(self):
        import struct as st
        sheet = fontsheet.read(self.nsw)
        theirs = bytearray(self.nsw)
        g = sheet.fonts[2].glyph("A")
        st.pack_into("<f", theirs, sheet.body + sheet.fonts[2].table + g.index * fontsheet.LETTER + 8, 3100 / 4096)
        self.pack("w", {NSW: bytes(theirs)}, {"name": "Their Fonts"})
        self.font_mod("a", font_entry({"0": "Box Sans"}), {"Box Sans.ttf": BOX}, name="Box")
        before = self.snapshot()
        with self.assertRaisesRegex(layer.LayerError, "Their Fonts already draws its own letters"):
            layer.check_font_plan(self.settings, self.wanted("w", "a"))
        with self.assertRaises(layer.LayerError):
            layer.sync(self.settings, self.wanted("w", "a"), lambda line: None)
        self.assertEqual(self.snapshot(), before)
        layer.check_font_plan(self.settings, self.wanted("a"))                      # alone it is fine


if __name__ == "__main__":
    unittest.main()
