"""Reading pieces, queries, actions, animation keys (assh.py), words and answers (query.py) and layout text (lang.py)."""
import struct
import tempfile
import unittest
from pathlib import Path

from app.layouts import assh, lang, query
from tests.layout_fixture import (GROUP, IMAGE, INSTANCE, SWITCH, TEXT, asset_body, make_lang, make_layout, node,
                                  tokens)

WORDS = ("SCOREBAR OUT_TAB 1ST_BASE_TAB IG BALLS STRIKES IS_BOTTOM SCORER AWAY_SCORE HOME_SCORE UI CAP_TEAM_CLR "
         "AWAY_TEAM_ID HOME_TEAM_ID OFF_TEAM_ID DEF_TEAM_ID LOGO QCOMP IF_Q_ELSE_INT TEMPLATE_QUERY_INX AWAY_TEAM "
         "HOME_TEAM TEAM_PROF SHORT_NAME INNING_STR TEAM_UI IS_CITY_CONNECT_ACTIVE ACT_BAR_IN ACT_BAR_OUT").split()


def words():
    return query.Words.from_list(WORDS)


def theme():
    bug = node(w=1920, h=1080, kids=[
        node(x=100, y=800, w=400, h=100, kids=[
            node(IMAGE, 0, 0, 400, 100, texture="plate", colour=0xFF8040FF),
            node(GROUP, 10, 10, 100, 40, query="[ UI CAP_TEAM_CLR [ AWAY_TEAM_ID , 0 ] ]", kids=[
                node(IMAGE, 0, 0, 100, 40, texture="")]),
            node(SWITCH, 200, 10, 60, 30, query="[ SCOREBAR OUT_TAB ]", looks=[None, 1, 2], kids=[
                node(IMAGE, 0, 0, 10, 10, texture="always"),
                node(IMAGE, 0, 0, 10, 10, texture="one_out"),
                node(IMAGE, 0, 0, 10, 10, texture="two_outs")]),
            node(TEXT, 10, 60, 80, 30, lang=7, size=24, font=9, align=1, colour=0x252C34FF),
            node(INSTANCE, 300, 10, 50, 50, asset="Parts\\Row", args=["[ HOME_TEAM_ID ]", "[ 2 ]"]),
            node(IMAGE, 0, 0, 40, 40, slot="[ UI LOGO [ HOME_TEAM_ID ] [ 3 ] ]")])])
    anims = [[((0,), [(0, [(0, -300.0), (10, 100.0)])]), ((0, 0), [(11, [(0, 0), (6, 255)])])],
             [((0,), [(1, [(0, 800.0), (5, 1200.0)])])]]
    body = asset_body(bug, anims, seen="Scorebar", actions={"ACT_BAR_IN": [0], "ACT_BAR_OUT": [1]})
    row = asset_body(node(w=50, h=50, kids=[node(TEXT, 0, 0, 50, 20, lang=8)]), seen="TeamRow")
    return make_layout([("PBInterface\\ScoreBar", body, 0), ("Parts\\Row", row, 1)])


class AsshDetail(unittest.TestCase):
    def setUp(self):
        self.lay = assh.Layout(theme())
        self.bug = self.lay.find("Scorebar")
        self.nodes = self.lay.nodes(self.bug)

    def by_kind(self, kind):
        return [n for n in self.nodes if n.kind == kind]

    def test_detail_image_text_switch_instance_group(self):
        lay, bug = self.lay, self.bug
        plate = self.by_kind(IMAGE)[0]
        d = lay.detail(bug, plate)
        self.assertEqual(d["texture"], assh.name_hash("plate"))
        self.assertEqual(d["colour"], (0xFF, 0x80, 0x40, 0xFF))
        self.assertEqual(lay.detail(bug, self.by_kind(IMAGE)[1])["texture"], None)
        text = lay.detail(bug, self.by_kind(TEXT)[0])
        self.assertEqual((text["lang"], text["size"], text["font"], text["align"]), (7, 24.0, 9, 1))
        self.assertEqual(text["outline"], (0, 0, 0, 0xFF))
        sw = lay.detail(bug, self.by_kind(SWITCH)[0])
        self.assertEqual(len(sw["looks"]), 3)
        self.assertIsNone(sw["looks"][0])
        kids = [n.off for n in self.nodes if n.depth == self.by_kind(SWITCH)[0].depth + 1
                and self.by_kind(SWITCH)[0].off < n.off < self.by_kind(SWITCH)[0].off + self.by_kind(SWITCH)[0].size]
        self.assertEqual(sw["looks"][1:], kids[1:])
        self.assertEqual(lay.tokens(bug, sw["query"]), tokens("[ SCOREBAR OUT_TAB ]"))
        inst = lay.detail(bug, self.by_kind(INSTANCE)[0])
        self.assertEqual(inst["asset"], assh.name_hash("Parts\\Row"))
        self.assertEqual([lay.tokens(bug, q) for q in inst["args"]], [tokens("[ HOME_TEAM_ID ]"), tokens("[ 2 ]")])
        group = [n for n in self.by_kind(GROUP) if lay.detail(bug, n)["query"]][0]
        self.assertEqual(lay.tokens(bug, lay.detail(bug, group)["query"]),
                         tokens("[ UI CAP_TEAM_CLR [ AWAY_TEAM_ID , 0 ] ]"))
        slot = lay.detail(bug, self.by_kind(IMAGE)[-1])
        self.assertIsNone(slot["texture"])
        self.assertEqual(lay.tokens(bug, slot["slot"]), tokens("[ UI LOGO [ HOME_TEAM_ID ] [ 3 ] ]"))

    def test_tokens_bounded(self):
        lay, bug = self.lay, self.bug
        self.assertEqual(lay.tokens(bug, 0), [])
        self.assertEqual(lay.tokens(bug, bug.size + 64), [])
        # a record claiming a huge list, or one past the body, reads as nothing
        sw = lay.detail(bug, self.by_kind(SWITCH)[0])
        rec = bug.body + sw["query"]
        struct.pack_into("<Q", lay.data, rec + 8, 0xFFFF)
        self.assertEqual(lay.tokens(bug, sw["query"]), [])
        struct.pack_into("<QQ", lay.data, rec, bug.size - 4, 4)
        self.assertEqual(lay.tokens(bug, sw["query"]), [])

    def test_actions_name_animations(self):
        acts = self.lay.actions(self.bug)
        self.assertEqual(acts, {assh.name_hash("ACT_BAR_IN"): [0], assh.name_hash("ACT_BAR_OUT"): [1]})
        anim = self.lay.animation(self.bug, 0)
        self.assertEqual(anim["frames"], 10)
        frame = self.by_kind(GROUP)[1]
        self.assertIn((frame.off, assh.P_X, [(0, -300.0), (10, 100.0)]), anim["tracks"])
        self.assertIn((self.by_kind(IMAGE)[0].off, assh.P_ALPHA, [(0, 0.0), (6, 255.0)]), anim["tracks"])
        self.assertEqual(self.lay.animation_count(self.bug), 2)
        self.assertIsNone(self.lay.animation(self.bug, 5))


class Queries(unittest.TestCase):
    def test_parse_nested(self):
        w = words()
        text = query.text(tokens("[ UI CAP_TEAM_CLR [ AWAY_TEAM_ID , 1 ] ]"), w)
        self.assertEqual(text, "UI CAP_TEAM_CLR [ AWAY_TEAM_ID , 1 ]")
        tree = query.parse(tokens("[ UI LOGO [ HOME_TEAM_ID ] [ 3 ] ]"), w)
        self.assertEqual(tree, ["UI", "LOGO", ["HOME_TEAM_ID"], [3]])
        self.assertEqual(query.text([assh.name_hash("NOT_A_WORD") ^ 1 | 0x80000000], w)[:1], "#")
        self.assertIsNone(query.parse([assh.name_hash("[")] * 3, w))      # never closed
        self.assertIsNone(query.parse(tokens("[ " * 40 + "]" * 40), w))   # too deep

    def test_answers_pretend_game(self):
        w = words()
        game = query.Game.from_dict({"away": {"abbr": "SD", "id": 28, "colour": "#2f241d", "colour2": "#ffc425"},
                                     "home": {"abbr": "HOU", "id": 10, "colour": "#002d62", "cc": True},
                                     "away_score": 3, "home_score": 11, "inning": 6, "bottom": True,
                                     "balls": 3, "strikes": 2, "outs": 2, "bases": [1, 0, 1]})

        def ask(q, args=()):
            return query.answer(query.parse(tokens(q), w), game, list(args))
        self.assertEqual(ask("[ SCOREBAR OUT_TAB ]"), 2)
        self.assertEqual(ask("[ SCOREBAR 1ST_BASE_TAB ]"), 1)
        self.assertEqual(ask("[ IG IS_BOTTOM ]"), 1)
        self.assertEqual(ask("[ SCORER HOME_SCORE ]"), 11)
        self.assertEqual(ask("[ HOME_TEAM TEAM_PROF SHORT_NAME ]"), "HOU")
        self.assertEqual(ask("[ SCOREBAR INNING_STR [ 1 ] ]"), "6TH")
        self.assertEqual(ask("[ UI CAP_TEAM_CLR [ AWAY_TEAM_ID , 1 ] ]"), (0xFF, 0xC4, 0x25))
        self.assertEqual(ask("[ UI CAP_TEAM_CLR [ OFF_TEAM_ID ] ]"), (0x00, 0x2D, 0x62))   # home bats in the bottom
        self.assertEqual(ask("[ TEAM_UI IS_CITY_CONNECT_ACTIVE [ HOME_TEAM_ID ] ]"), 1)
        self.assertEqual(ask("[ UI LOGO [ HOME_TEAM_ID ] [ 3 ] ]"), {"logo": 3, "abbr": "HOU", "cc": True})
        self.assertEqual(ask("[ IF_Q_ELSE_INT [ QCOMP [ SCOREBAR OUT_TAB , == , 2 ] , 7 , 9 ] ]"), 7)
        self.assertEqual(ask("[ UI TEMPLATE_QUERY_INX [ 1 ] ]", ["a", "b"]), "b")
        self.assertIsNone(ask("[ SCOREBAR SOMETHING_ELSE ]"))

    def test_words_from_module_cached(self):
        with tempfile.TemporaryDirectory() as tmp:
            blob = b"\0\0SCOREBAR\0OUT_TAB\0junk!x\0IG\0"
            data = bytearray(0x100)
            data[:4] = b"NSO0"
            off = len(data)
            struct.pack_into("<III", data, 0x20, off, 0, len(blob))   # ro segment, stored as it is
            struct.pack_into("<I", data, 0x64, len(blob))
            module = Path(tmp) / "main"
            module.write_bytes(bytes(data) + blob)
            w = query.Words.from_module(module, Path(tmp) / "cache")
            self.assertEqual(w.name(assh.name_hash("OUT_TAB")), "OUT_TAB")
            self.assertEqual(w.name(assh.name_hash("[")), "[")
            module.write_bytes(b"gone")       # the cache answers while the module is unchanged in size and time
            self.assertTrue(any((Path(tmp) / "cache").iterdir()))


class Lang(unittest.TestCase):
    def test_lang_fixed_and_live(self):
        data = make_lang({5: "ON DECK", 9: "Double^n^PLAY"},
                         {7: ("^d0^-^d1^", ["[ IG BALLS ]", "[ IG STRIKES ]"]), 8: ("^d0^", ["[ SCORER HOME_SCORE ]"])})
        text = lang.read(data)
        self.assertEqual(text.fixed, {5: "ON DECK", 9: "Double^n^PLAY"})
        self.assertEqual(text.live[7][0], "^d0^-^d1^")
        self.assertEqual(text.live[7][1], [tokens("[ IG BALLS ]"), tokens("[ IG STRIKES ]")])
        self.assertEqual(text.live[8][1], [tokens("[ SCORER HOME_SCORE ]")])
        self.assertEqual(lang.read(b"junk").fixed, {})
        self.assertEqual(lang.plain("^s18^Exit^n^MPH ^b2^^c3^x"), "Exit\nMPH x")


if __name__ == "__main__":
    unittest.main()
