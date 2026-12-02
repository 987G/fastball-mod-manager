"""Piece edits (assh.py primitives, edits.py) and the recipe kinds that use them (recipe.py)."""
import struct
import unittest

from app.layouts import assh, edits, recipe
from tests.layout_fixture import GROUP, IMAGE, INSTANCE, TEXT, asset_body, make_layout, node

FILE = "NSW/UI/GAME/THEME1.NSW"


def theme():
    bug = node(w=1920, h=1080, kids=[
        node(x=100, y=800, w=400, h=100, kids=[
            node(IMAGE, 0, 0, 400, 100, texture="plate", colour=0xCECECEFF),
            node(IMAGE, 10, 10, 16, 16, texture="circle_32x32", colour=0xFFFFFFFF),
            node(IMAGE, 40, 10, 16, 16, texture="circle_32x32", colour=0xCECECEFF),
            node(IMAGE, 70, 10, 30, 8, texture="", colour=0xCECECEFF),
            node(TEXT, 10, 60, 80, 30, size=20, font=9, colour=0x252C34FF),
            node(TEXT, 100, 60, 80, 30, size=16, font=4, colour=0xCECECEFF),
            node(INSTANCE, 300, 10, 50, 50, asset="Parts\\Row")])])
    # the second circle slides in along x and grows; the frame slides in along y
    anims = [[((0, 1), [(0, [(0, -50.0), (10, 10.0)]), (7, [(0, 8.0), (10, 16.0)])]),
              ((0,), [(1, [(0, 1100.0), (10, 800.0)])])],
             [((0, 0), [(11, [(0, 0), (10, 255)])])]]          # the plate fades in
    row = asset_body(node(w=50, h=50, kids=[node(IMAGE, 0, 0, 50, 20, texture="circle_32x32", colour=0xCECECEFF)]),
                     seen="TeamRow")
    other = asset_body(node(w=50, h=50, kids=[node(IMAGE, 0, 0, 50, 20, texture="circle_32x32",
                                                   colour=0xCECECEFF)]), seen="Elsewhere")
    return make_layout([("PBInterface\\ScoreBar", asset_body(bug, anims, seen="Scorebar"), 0),
                        ("Parts\\Row", row, 1), ("Parts\\Other", other, 1)])


def pieces(lay, name="Scorebar"):
    a = lay.find(name)
    return a, [n for n in lay.nodes(a) if n.kind in (IMAGE, TEXT)]


def colour(lay, n):
    return tuple(lay.data[n.off:n.off + 4])


class Primitives(unittest.TestCase):
    def test_shift_moves_keys_from_base(self):
        lay = assh.Layout(theme())
        a, ps = pieces(lay)
        circle = ps[1]
        lay.shift(a, circle, 5, 2)
        lay.shift(a, circle, 5, 0)          # a second shift adds to the first, keys still from the base
        n = lay.nodes(a)[[x.off for x in lay.nodes(a)].index(circle.off)]
        self.assertEqual((n.x, n.y), (20.0, 12.0))
        anim = lay.animation(a, 0)
        xs = [k for off, prop, k in anim["tracks"] if off == circle.off and prop == assh.P_X][0]
        self.assertEqual(xs, [(0, -40.0), (10, 20.0)])

    def test_resize_scales_size_keys(self):
        lay = assh.Layout(theme())
        a, ps = pieces(lay)
        circle = ps[1]
        lay.resize(a, circle, 1.5)
        n = [x for x in lay.nodes(a) if x.off == circle.off][0]
        self.assertEqual((n.w, n.h), (24.0, 24.0))
        ws = [k for off, prop, k in lay.animation(a, 0)["tracks"] if off == circle.off and prop == assh.P_W][0]
        self.assertEqual(ws, [(0, 12.0), (10, 24.0)])

    def test_tint_alpha_texture_text(self):
        lay = assh.Layout(theme())
        a, ps = pieces(lay)
        lay.tint(ps[0], (1, 2, 3))
        lay.alpha(ps[0], 0x40)
        self.assertEqual(colour(lay, ps[0]), (1, 2, 3, 0x40))
        lay.texture(ps[0], assh.name_hash("gradient"))
        self.assertEqual(lay.detail(a, ps[0])["texture"], assh.name_hash("gradient"))
        lay.text_style(ps[4], size=30, font=12, align=2, outline=(9, 9, 9, 255))
        d = lay.detail(a, ps[4])
        self.assertEqual((d["size"], d["font"], d["align"], d["outline"]), (30.0, 12, 2, (9, 9, 9, 255)))


class Recipes(unittest.TestCase):
    def build(self, *entries):
        data = theme()
        b = recipe.Build(data, data, FILE)
        for e in entries:
            b.apply(e, "Test Mod")
        return assh.Layout(b.bytes())

    def test_pieces_tint_opacity_size_shift(self):
        lay = self.build({"file": FILE, "asset": "Scorebar",
                          "pieces": [{"texture": "plate", "opacity": 0},
                                     {"texture": "circle_32x32", "color": "#ffb000", "size": 1.5, "dx": 2, "dy": -1},
                                     {"texture": "", "use": "gradient"}]})
        a, ps = pieces(lay)
        self.assertEqual(colour(lay, ps[0])[3], 0)
        self.assertEqual(colour(lay, ps[1]), (0xFF, 0xB0, 0x00, 0xFF))
        self.assertEqual(colour(lay, ps[2]), (0xFF, 0xB0, 0x00, 0xFF))
        self.assertEqual((ps[1].x, ps[1].y, ps[1].w), (12.0, 9.0, 24.0))
        self.assertEqual(lay.detail(a, ps[3])["texture"], assh.name_hash("gradient"))
        # pieces rules reach the entry's own asset only, not the rows it shows (MTSM's rule)
        self.assertEqual(colour(lay, pieces(lay, "TeamRow")[1][0])[:3], (0xCE, 0xCE, 0xCE))
        self.assertEqual(colour(lay, pieces(lay, "Elsewhere")[1][0])[:3], (0xCE, 0xCE, 0xCE))

    def test_colours_from_to_kind_texture(self):
        lay = self.build({"file": FILE, "asset": "Scorebar",
                          "colours": [{"from": "#CECECE", "kind": "image", "texture": "circle_32x32", "to": "#18202e"},
                                      {"from": "#cecece", "kind": "text", "to": "#ffffff"},
                                      {"from": "#cecece", "texture": "", "opacity": 50}]})
        a, ps = pieces(lay)
        self.assertEqual(colour(lay, ps[0]), (0xCE, 0xCE, 0xCE, 0xFF))          # plate: other texture
        self.assertEqual(colour(lay, ps[2]), (0x18, 0x20, 0x2E, 0xFF))
        self.assertEqual(colour(lay, ps[1]), (0xFF, 0xFF, 0xFF, 0xFF))          # white circle: not "from"
        self.assertEqual(colour(lay, ps[5]), (0xFF, 0xFF, 0xFF, 0xFF))          # the grey text
        self.assertEqual(colour(lay, ps[3]), (0xCE, 0xCE, 0xCE, 128))           # the plain box at half
        self.assertEqual(colour(lay, pieces(lay, "TeamRow")[1][0])[:3], (0x18, 0x20, 0x2E))

    def test_text_size_font_only_font(self):
        lay = self.build({"file": FILE, "asset": "Scorebar",
                          "text": {"size": "x1.5", "font": 10, "color": "#ffffff", "only_font": 9}})
        a, ps = pieces(lay)
        d0, d1 = lay.detail(a, ps[4]), lay.detail(a, ps[5])
        self.assertEqual((d0["size"], d0["font"], colour(lay, ps[4])), (30.0, 10, (255, 255, 255, 255)))
        self.assertEqual((d1["size"], d1["font"]), (16.0, 4))
        lay = self.build({"file": FILE, "asset": "Scorebar", "text": {"size": 12}})
        a, ps = pieces(lay)
        self.assertEqual([lay.detail(a, p)["size"] for p in ps[4:6]], [12.0, 12.0])

    def test_move_then_pieces_in_one_entry(self):
        lay = self.build({"file": FILE, "asset": "Scorebar", "x": 40, "y": 30,
                          "pieces": [{"texture": "plate", "dx": 3}]})
        a, ps = pieces(lay)
        self.assertEqual(lay.frame(a).x, 40.0)
        self.assertEqual(ps[0].x, 3.0)

    def test_node_edits_by_offset(self):
        data = theme()
        lay = assh.Layout(data)
        a, ps = pieces(lay)
        circle = ps[1].off - a.body
        out = edits.apply_nodes(assh.Layout(data), [
            {"asset": f"{a.hash:08x}", "node": circle, "color": "#102030", "opacity": 50, "dx": 4, "size": 2},
            {"asset": f"{a.hash:08x}", "node": ps[4].off - a.body, "font": 3, "text_size": 22, "align": "right",
             "outline": "#ff0000"},
            {"asset": f"{a.hash:08x}", "node": ps[0].off - a.body, "hide": True}])
        a, ps = pieces(out)
        self.assertEqual(colour(out, ps[1]), (0x10, 0x20, 0x30, 128))
        self.assertEqual((ps[1].x, ps[1].w), (14.0, 32.0))
        d = out.detail(a, ps[4])
        self.assertEqual((d["font"], d["size"], d["align"], d["outline"]), (3, 22.0, 2, (255, 0, 0, 255)))
        self.assertEqual(colour(out, ps[0])[3], 0)
        with self.assertRaises(edits.EditError):
            edits.apply_nodes(assh.Layout(data), [{"asset": f"{a.hash:08x}", "node": 3, "dx": 1}])

    def test_engine_kinds_still_blocked(self):
        for extra in ({"match": "x"}, {"designs": [{}]}, {"pieces": [{"texture": "a", "dx": 1}]}):
            entry = {"file": FILE, **extra}
            engine = "pieces" not in extra       # MTSM's designer and board matching say so (7b)
            self.assertEqual(recipe.problem(entry), recipe.MTSM_ENGINE if engine else recipe.UNSUPPORTED, extra)
        ok = {"file": FILE, "asset": "Scorebar", "pieces": [{"texture": "a", "opacity": 10}],
              "colours": [{"from": "#000000", "to": "#ffffff"}], "text": {"size": "x2"}}
        self.assertIsNone(recipe.problem(ok))
        self.assertEqual(recipe.describe(ok), ["restyled pieces of Scorebar", "recoloured Scorebar",
                                               "restyled the text of Scorebar"])

    def test_unknown_rule_key_blocks(self):
        bad = [{"pieces": [{"texture": "a", "glow": 1}]}, {"pieces": [{"opacity": 5}]},
               {"pieces": [{"texture": "a", "opacity": 101}]}, {"pieces": [{"texture": "a", "color": "red"}]},
               {"pieces": [{"texture": "a", "size": 0}]}, {"colours": [{"to": "#ffffff"}]},
               {"colours": [{"from": "#fff", "to": "#ffffff"}]}, {"colours": [{"from": "#000000", "kind": "box"}]},
               {"text": {"size": "big"}}, {"text": {"font": 99}}, {"text": {"shadow": 1}}, {"text": "x"},
               {"pieces": [{"texture": "a"}] * 300}]
        for extra in bad:
            entry = {"file": FILE, "asset": "Scorebar", **extra}
            self.assertIsNotNone(recipe.problem(entry), extra)

    def test_rule_matching_nothing_changes_nothing(self):
        data = theme()
        b = recipe.Build(data, data, FILE)
        b.apply({"file": FILE, "asset": "Scorebar", "pieces": [{"texture": "nothing_here", "opacity": 0}]},
                "Test Mod")
        self.assertEqual(b.bytes(), data)


class MtsmRules(unittest.TestCase):
    """Behaviour rows from the review's comparison with MTSM (findings C1, I2-I5, m1, m2)."""

    def build(self, *entries):
        data = theme()
        b = recipe.Build(data, data, FILE)
        for e in entries:
            b.apply(e, "Test Mod")
        return b, assh.Layout(b.bytes())

    def test_colours_without_kind_skip_groups_and_instances(self):
        _b, lay = self.build({"file": FILE, "asset": "Scorebar", "colours": [{"from": "#ffffff", "to": "#000000"}]})
        a = lay.find("Scorebar")
        groups = [n for n in lay.nodes(a) if n.kind in (GROUP, INSTANCE)]
        self.assertTrue(groups)
        self.assertTrue(all(colour(lay, n) == (255, 255, 255, 255) for n in groups))
        row = lay.find("TeamRow")
        self.assertEqual(colour(lay, lay.nodes(row)[0]), (255, 255, 255, 255))   # the row's own group too
        self.assertEqual(colour(lay, pieces(lay)[1][1]), (0, 0, 0, 255))            # the white circle

    def test_colours_first_matching_rule_wins_so_two_rules_swap(self):
        _b, lay = self.build({"file": FILE, "asset": "Scorebar",
                              "colours": [{"from": "#cecece", "to": "#ffffff"}, {"from": "#ffffff", "to": "#cecece"}]})
        _a, ps = pieces(lay)
        self.assertEqual(colour(lay, ps[0])[:3], (255, 255, 255))   # plate: grey -> white, not back again
        self.assertEqual(colour(lay, ps[1])[:3], (0xCE, 0xCE, 0xCE))   # white circle -> grey

    def test_pieces_only_on_the_entrys_own_asset(self):
        _b, lay = self.build({"file": FILE, "asset": "Scorebar", "pieces": [{"texture": "circle_32x32",
                                                                            "color": "#00ff00"}]})
        self.assertEqual(colour(lay, pieces(lay)[1][1])[:3], (0, 255, 0))
        self.assertEqual(colour(lay, pieces(lay, "TeamRow")[1][0])[:3], (0xCE, 0xCE, 0xCE))

    def alpha_keys(self, lay):
        a, ps = pieces(lay)
        anim = lay.animation(a, 1)
        return [k for off, prop, k in anim["tracks"] if off == ps[0].off and prop == assh.P_ALPHA][0]

    def test_opacity_and_hide_rescale_alpha_keys(self):
        _b, lay = self.build({"file": FILE, "asset": "Scorebar", "pieces": [{"texture": "plate", "opacity": 50}]})
        self.assertEqual(colour(lay, pieces(lay)[1][0])[3], 128)
        self.assertEqual(self.alpha_keys(lay), [(0, 0.0), (10, 128.0)])
        data = theme()
        lay = assh.Layout(data)
        a, ps = pieces(lay)
        out = edits.apply_nodes(lay, [{"asset": f"{a.hash:08x}", "node": ps[0].off - a.body, "hide": True}])
        self.assertEqual(self.alpha_keys(out), [(0, 0.0), (10, 0.0)])

    def test_text_comes_before_colours(self):
        _b, lay = self.build({"file": FILE, "asset": "Scorebar", "text": {"color": "#123456"},
                              "colours": [{"from": "#123456", "kind": "text", "to": "#abcdef"}]})
        _a, ps = pieces(lay)
        self.assertEqual(colour(lay, ps[4])[:3], (0xAB, 0xCD, 0xEF))

    def test_list_matching_nothing_skips_rest_of_entry_with_a_note(self):
        b, lay = self.build({"file": FILE, "asset": "Scorebar", "pieces": [{"texture": "nothing", "opacity": 0}],
                             "colours": [{"from": "#cecece", "to": "#000000"}]})
        self.assertEqual(colour(lay, pieces(lay)[1][0])[:3], (0xCE, 0xCE, 0xCE))   # colours skipped
        self.assertEqual(len(b.notes), 1)
        self.assertIn("Test Mod", b.notes[0])

    def test_text_size_writes_only_the_active_field(self):
        lay = assh.Layout(theme())
        a, ps = pieces(lay)
        n = ps[4]
        struct.pack_into("<HH", lay.data, n.off + 0x58, 320, 0)     # base 20 px, no drawn size
        struct.pack_into("<H", lay.data, n.off + 0x60, 0)
        lay.text_style(n, size=30)
        self.assertEqual(struct.unpack_from("<H", lay.data, n.off + 0x58)[0], 480)
        self.assertEqual(struct.unpack_from("<H", lay.data, n.off + 0x60)[0], 0)
        struct.pack_into("<H", lay.data, n.off + 0x60, 320)
        lay.text_style(n, size=0.01)
        self.assertEqual(struct.unpack_from("<H", lay.data, n.off + 0x60)[0], 16)   # at least 1 px
        self.assertEqual(struct.unpack_from("<H", lay.data, n.off + 0x58)[0], 480)

    def test_text_align_and_outline(self):
        lay = assh.Layout(theme())
        a, ps = pieces(lay)
        lay.data[ps[4].off + 0x43] = 0x80                     # the outline's alpha is kept
        b = recipe.Build(lay.bytes(), theme(), FILE)
        b.apply({"file": FILE, "asset": "Scorebar", "text": {"align": "right", "outline": "#102030"}}, "Test Mod")
        out = assh.Layout(b.bytes())
        a, ps = pieces(out)
        d = out.detail(a, ps[4])
        self.assertEqual((d["align"], d["outline"]), (2, (0x10, 0x20, 0x30, 0x80)))
        for word, bits in (("left", 0), ("centre", 1), ("center", 1)):
            _b, lay = self.build({"file": FILE, "asset": "Scorebar", "text": {"align": word}})
            self.assertEqual(lay.detail(*pieces(lay)[:1], pieces(lay)[1][4])["align"], bits)

    def test_text_list_applied_in_order(self):
        _b, lay = self.build({"file": FILE, "asset": "Scorebar",
                              "text": [{"size": 10}, {"size": "x2", "only_font": 9}]})
        a, ps = pieces(lay)
        self.assertEqual([lay.detail(a, p)["size"] for p in ps[4:6]], [20.0, 10.0])

    def test_colours_solid_skips_see_through_pieces(self):
        lay = assh.Layout(theme())
        a, ps = pieces(lay)
        lay.data[ps[0].off + 3] = 0xEF                         # the plate below 0xF0: skipped
        lay.data[ps[2].off + 3] = 0xF0                         # the grey circle at 0xF0: taken
        b = recipe.Build(lay.bytes(), theme(), FILE)
        b.apply({"file": FILE, "asset": "Scorebar", "colours": [{"from": "#cecece", "to": "#000000", "solid": True}]},
                "Test Mod")
        out = assh.Layout(b.bytes())
        _a, ps = pieces(out)
        self.assertEqual(colour(out, ps[0])[:3], (0xCE, 0xCE, 0xCE))
        self.assertEqual(colour(out, ps[2])[:3], (0, 0, 0))

    def test_colours_texture_rule_reaches_kind_04(self):
        bug = node(w=1920, h=1080, kids=[node(x=10, y=10, w=100, h=40, kids=[
            node(0x04, 0, 0, 16, 16, texture="circle_32x32", colour=0xFFFFFFFF),
            node(IMAGE, 20, 0, 16, 16, texture="other", colour=0xFFFFFFFF)])])
        data = make_layout([("PBInterface\\ScoreBar", asset_body(bug, seen="Scorebar"), 0)])
        b = recipe.Build(data, data, FILE)
        b.apply({"file": FILE, "asset": "Scorebar",
                 "colours": [{"from": "#ffffff", "texture": "circle_32x32", "to": "#000000"}]}, "Test Mod")
        out = assh.Layout(b.bytes())
        kinds = {n.kind: colour(out, n)[:3] for n in out.nodes(out.find("Scorebar")) if n.kind in (0x04, IMAGE)}
        self.assertEqual(kinds, {0x04: (0, 0, 0), IMAGE: (255, 255, 255)})


if __name__ == "__main__":
    unittest.main()
