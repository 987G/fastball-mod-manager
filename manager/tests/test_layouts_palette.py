"""Board colours and matching (app/layouts/palette.py)."""
import unittest

from app.layouts import palette, recipe
from app.layouts.assh import Layout
from tests import layout_fixture as fx

BOARD = "NSW/STADIUMS/HOU/SCOREBOARD/HOU.NSW"


def board() -> bytes:
    """A board: a jumbotron screen (dark plate, light text-ish boxes, an orange accent, the club's navy) showing a
    shared panel, and a lineup screen."""
    jumbo = fx.asset_body(fx.node(w=2048, h=694, kids=[
        fx.node(fx.IMAGE, 0, 0, 2048, 694, colour=0x101418FF, texture=""),
        fx.node(fx.IMAGE, 10, 10, 100, 30, colour=0xF0F0F0FF, texture=""),
        fx.node(fx.IMAGE, 10, 50, 100, 30, colour=0xF0F0F0FF, texture=""),
        fx.node(fx.IMAGE, 10, 90, 100, 30, colour=0xEB6E1FFF, texture=""),
        fx.node(fx.IMAGE, 10, 130, 100, 30, colour=0x002D62FF, texture=""),
        fx.node(fx.IMAGE, 10, 170, 100, 30, colour=0x12345600, texture=""),     # hidden: not counted
        fx.node(fx.INSTANCE, 0, 300, 400, 100, asset="Panel")]), seen="HOU_Jumbotron")
    panel = fx.asset_body(fx.node(w=400, h=100, kids=[fx.node(fx.IMAGE, 0, 0, 400, 100, colour=0x7F8890FF,
                                                              texture="")]), seen="PanelPiece")
    lineup = fx.asset_body(fx.node(w=1024, h=2048, kids=[fx.node(fx.IMAGE, 0, 0, 10, 10, colour=0x101418FF,
                                                                 texture="")]), seen="HOU_LineUp")
    return fx.make_layout([("HOU_Jumbotron", jumbo, 0), ("HOU_LineUp", lineup, 0), ("Panel", panel, 1)])


class PaletteTests(unittest.TestCase):
    def test_layout_colours_top(self):
        lay = Layout(board())
        self.assertEqual([a.seen for a in palette.screens(lay)], ["HOU_Jumbotron", "HOU_LineUp"])
        found = palette.counts(lay, palette.screens(lay))
        self.assertEqual(palette.top(found)[:2], [{"colour": "#101418", "count": 2},
                                                   {"colour": "#f0f0f0", "count": 2}])
        self.assertIn("#7f8890", found)          # the shown panel counts
        self.assertNotIn("#123456", found)

    def test_match_palette(self):
        pal = palette.palette({"#0c0c0c": 5, "#ffffff": 4, "#ffd24a": 3, "#c0392b": 1})
        self.assertEqual(pal, {"dark": "#0c0c0c", "light": "#ffffff", "accents": ["#ffd24a", "#c0392b"]})
        lay = Layout(board())
        rules = palette.match(palette.counts(lay, palette.screens(lay)), pal)
        self.assertIn({"from": "#101418", "to": "#0c0c0c"}, rules)
        self.assertIn({"from": "#f0f0f0", "to": "#ffffff"}, rules)
        self.assertEqual({r["from"] for r in rules}, {"#101418", "#f0f0f0", "#eb6e1f", "#002d62", "#7f8890"})
        entries = palette.recolour_rules(lay, BOARD, rules, font=25)
        self.assertEqual([e["asset"] for e in entries], ["HOU_Jumbotron", "HOU_LineUp"])
        for e in entries:   # MTSM's own documented colours entries, which the manager carries out
            self.assertEqual(recipe.kind(e), "colours+text")

    def test_match_keep_park_colour(self):
        pal = palette.palette({"#0c0c0c": 5, "#ffffff": 4, "#ffd24a": 3})
        lay = Layout(board())
        rules = palette.match(palette.counts(lay, palette.screens(lay)), pal, keep=["#002d62", "#eb6e1f"])
        self.assertNotIn("#002d62", {r["from"] for r in rules})
        self.assertNotIn("#eb6e1f", {r["from"] for r in rules})
        self.assertEqual(palette.PARKS["HOU"], "hou")


if __name__ == "__main__":
    unittest.main()
