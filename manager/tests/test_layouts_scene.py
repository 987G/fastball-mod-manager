"""Draw lists for the sandbox (scene.py) on synthetic layouts."""
import unittest

from app.layouts import assh, lang, query, scene
from tests.layout_fixture import make_lang
from tests.test_layouts_query import theme, words

GAME = {"away": {"abbr": "SD", "id": 28, "colour": "#2f241d"}, "home": {"abbr": "HOU", "id": 10, "cc": True},
        "away_score": 3, "home_score": 11, "inning": 6, "balls": 3, "strikes": 2, "outs": 2}


def build(forced=None, game=GAME):
    lay = assh.Layout(theme())
    text = lang.read(make_lang({8: "ROW"}, {7: ("^d0^-^d1^ ^s18^^d2^", ["[ IG BALLS ]", "[ IG STRIKES ]",
                                                                         "[ SCOREBAR NOT_KNOWN ]"])}))
    return lay, scene.build(lay, lay.find("Scorebar"), query.Game.from_dict(game), words(), text, forced)


class Scene(unittest.TestCase):
    def test_overlays(self):
        lay = assh.Layout(theme())
        self.assertEqual([o["name"] for o in scene.overlays(lay)], ["Scorebar"])   # TeamRow is not screen-sized
        self.assertEqual(scene.overlays(lay)[0]["x"], 100.0)

    def test_scene_boxes_colours_switch_instance(self):
        lay, sc = build()
        nodes = sc["nodes"]
        frame = nodes[1]
        self.assertEqual((frame["kind"], frame["x"], frame["y"], frame["parent"]), ("group", 100.0, 800.0, 0))
        plate = nodes[2]
        self.assertEqual((plate["texture"], plate["colour"]), (f"{assh.name_hash('plate'):08x}", [255, 128, 64, 255]))
        tinted = [n for n in nodes if n["tint"] and n["kind"] == "group"][0]
        self.assertEqual(tinted["tint"], [0x2F, 0x24, 0x1D])                  # away colour
        self.assertEqual(nodes[tinted["id"] + 1]["tint"], [0x2F, 0x24, 0x1D])  # its plain art takes it
        sw = sc["switches"][0]
        self.assertEqual((sw["looks"], sw["picked"], sw["guessed"]), (3, 2, False))   # two outs
        drawn = {n["texture"] for n in nodes if n["parent"] == sw["node"]}
        self.assertEqual(drawn, {f"{assh.name_hash('always'):08x}", f"{assh.name_hash('two_outs'):08x}"})
        _, forced = build({sw["key"]: 1})
        drawn = {n["texture"] for n in forced["nodes"] if n["parent"] == sw["node"]}
        self.assertIn(f"{assh.name_hash('one_out'):08x}", drawn)
        inst = [n for n in nodes if n["kind"] == "instance"][0]
        row = [n for n in nodes if n["parent"] == inst["id"]]
        self.assertEqual(len(row), 1)
        self.assertEqual([n["text"] for n in nodes if n["parent"] == row[0]["id"]], ["ROW"])
        self.assertEqual(sc["logos"], [{"pack": "NSW/UI/ART/TEXTURES/LOGO3.TEX", "name": "logo3_hou_cc"}])
        self.assertIn(f"{assh.name_hash('plate'):08x}", sc["textures"])

    def test_scene_text_live_values(self):
        _, sc = build()
        texts = [n for n in sc["nodes"] if n["kind"] == "text"]
        live = [n for n in texts if n["text"].startswith("3-2")][0]
        self.assertEqual(live["text"], "3-2 ")
        self.assertEqual((live["font"], live["size"], live["align"]), (9, 24.0, 1))
        self.assertGreaterEqual(sc["guessed"], 1)          # NOT_KNOWN

    def test_animations_named_and_tracks(self):
        lay = assh.Layout(theme())
        a = lay.find("Scorebar")
        anims = scene.animations(lay, a, words())
        self.assertEqual([(x["index"], x["name"]) for x in anims], [(0, "ACT_BAR_IN"), (1, "ACT_BAR_OUT")])
        tr = scene.tracks(lay, a, 0)
        frame = lay.frame(a)
        self.assertIn({"key": f"{a.hash:08x}:{frame.off - a.body}", "prop": 0, "keys": [[0, -300.0], [10, 100.0]]},
                      tr["tracks"])
        self.assertIsNone(scene.tracks(lay, a, 9))
        self.assertEqual(scene.default_scene(lay, a), 0)       # the one alpha key ends at 255


if __name__ == "__main__":
    unittest.main()
