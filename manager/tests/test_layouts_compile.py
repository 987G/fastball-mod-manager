"""Compiling designs into layouts (app/layouts/compile.py) and adding words to a .LANG_EN (lang.add_rows)."""
import struct
import unittest

from app.layouts import compile as cp
from app.layouts import lang, query, scene
from app.layouts.assh import Layout, name_hash
from tests import layout_fixture as fx

WORDS = query.Words.from_list(["SCORER", "AWAY_SCORE", "HOME_SCORE", "OUTS", "AWAY_TEAM", "HOME_TEAM", "TEAM_PROF",
                               "SHORT_NAME", "IG", "IS_BOTTOM", "BALLS", "STRIKES", "UI", "LOGO", "HOME_TEAM_ID",
                               "AWAY_TEAM_ID", "CAP_TEAM_CLR", "QCOMP", "IF_Q_ELSE_INT", "TEAM_UI",
                               "IS_CITY_CONNECT_ACTIVE", "ACT_BATTER_BAR_IN", "ACT_SCOREBAR_OFF"])

DESIGN = {"name": "SMM_Test", "size": [700, 46], "x": 600, "y": 980, "pieces": [
    {"box": [0, 0, 700, 46], "color": "#0c0c0c", "opacity": 88},
    {"text": "^d0^", "data": ["AWAY_TEAM TEAM_PROF SHORT_NAME"], "at": [14, 5, 80, 36], "size": 30, "align": "left"},
    {"text": "^d0^", "data": ["SCORER AWAY_SCORE"], "at": [96, 5, 54, 36], "size": 30, "color": "#ffd24a"},
    {"logo": "home", "kind": 2, "at": [640, 3, 40, 40]},
    {"team": "home", "at": [186, 0, 150, 46], "opacity": 70},
    {"switch": "IG IS_BOTTOM", "at": [354, 5, 50, 36], "looks": [
        [{"text": "TOP", "at": [0, 0, 50, 36], "size": 22}],
        [{"text": "BOT", "at": [0, 0, 50, 36], "size": 22}]]},
    {"text": "^d0^ OUT", "data": ["SCORER OUTS"], "at": [584, 5, 104, 36], "size": 26, "align": "right"},
    {"box": [600, 40, 8, 4], "color": "#ffc83d", "when": {"data": "SCORER OUTS", "is": ">=", "value": 2}}]}


def theme() -> bytes:
    """A theme: Scorebar -> frame -> [plate copy, batter bar (animated by ACT_BATTER_BAR_IN), a logo image], and
    a plate asset in the second table."""
    root = fx.node(w=1920, h=1080, kids=[
        fx.node(x=1390, y=838, w=473, h=192, kids=[
            fx.node(fx.INSTANCE, 0, 0, 473, 105, asset="Parts\\Plate"),
            fx.node(x=0, y=150, w=400, h=40, kids=[fx.node(fx.IMAGE, 5, 5, 50, 20, texture="bar_tex")]),
            fx.node(fx.IMAGE, 300, 10, 60, 60, texture="stock_logo")])])
    bug = fx.asset_body(root, [[((0, 1), [(0, [(0, -400.0), (8, 0.0)])])], [((0, 2), [(11, [(0, 0), (5, 255)])])]],
                        seen="Scorebar", actions={"ACT_BATTER_BAR_IN": [0], "ACT_SCOREBAR_OFF": [1]})
    plate = fx.asset_body(fx.node(w=473, h=105, kids=[fx.node(fx.IMAGE, 0, 0, 473, 105, texture="plate_tex")]),
                          seen="PlatePiece")
    other = fx.asset_body(fx.node(w=1920, h=1080, kids=[fx.node(fx.IMAGE, 0, 0, 10, 10, texture="bar_tex")]),
                          seen="Ticker")
    return fx.make_layout([("PBInterface\\ScoreBar", bug, 0), ("Ticker", other, 0), ("Parts\\Plate", plate, 1)])


def game():
    return query.Game.from_dict({"away": {"abbr": "SD", "id": 28}, "home": {"abbr": "HOU", "id": 10,
                                                                          "colour": "#002d62"},
                                 "away_score": 3, "home_score": 11, "bottom": True, "outs": 2})


class CompileTests(unittest.TestCase):
    def built(self, d=DESIGN, **kw):
        r = cp.build(theme(), d, words=WORDS, **kw)
        lay = Layout(r.nsw)
        text = lang.read(cp.lang_bytes(fx.make_lang({}, {}), d, WORDS))
        return r, lay, text

    def test_compile_reads_back(self):
        r, lay, text = self.built()
        new = lay.find("SMM_Test")
        self.assertIsNotNone(new)
        self.assertEqual(new.hash, r.asset)
        kinds = [n.kind for n in lay.nodes(new)]
        self.assertEqual(kinds.count(0x22), 5)
        self.assertEqual(kinds.count(0x1C), 2)
        sc = scene.build(lay, lay.find("Scorebar"), game(), WORDS, text)
        mine = [n for n in sc["nodes"] if n["key"].startswith(f"{r.asset:08x}:")]
        texts = [n["text"] for n in mine if n["kind"] == "text"]
        self.assertEqual(texts, ["SD", "3", "BOT", "2 OUT"])
        logo = [n["logo"] for n in mine if n["logo"]]
        self.assertEqual(logo, [{"pack": scene.LOGO_PACK.format(2), "name": "logo2_hou"}])
        tints = [n["tint"] for n in mine if n["tint"]]
        self.assertIn([0x00, 0x2D, 0x62], tints)
        lit = [n for n in mine if n["colour"][:3] == [0xFF, 0xC8, 0x3D]]
        self.assertEqual(len(lit), 1)                       # two outs: the rule's look is drawn
        # the carrier points at the design, white, the design's size and place
        bug = lay.find("Scorebar")
        plate = [n for n in lay.nodes(bug) if n.kind == 0x1E][0]
        self.assertEqual(lay.detail(bug, plate)["asset"], r.asset)
        self.assertEqual((plate.x + 1390, plate.y + 838, plate.w, plate.h), (600, 980, 700, 46))
        self.assertEqual(lay.detail(bug, plate)["colour"], (255, 255, 255, 255))
        where_paths = set(map(tuple, r.where.values()))
        self.assertIn((5,), where_paths)

    def test_compile_hides_stock_keeps_bars(self):
        r, lay, _t = self.built()
        bug = lay.find("Scorebar")
        frame_kids = [n for n in lay.nodes(bug) if n.depth == 2]
        self.assertEqual([lay.data[n.off + 3] for n in frame_kids], [255, 0, 0])
        # the hidden logo's fade-in keys are 0 too
        anim = lay.animation(bug, 1)
        self.assertEqual([k[1] for k in anim["tracks"][0][2]], [0.0, 0.0])
        r2, lay2, _t = self.built(dict(DESIGN, bars=True))
        bug2 = lay2.find("Scorebar")
        kids2 = [n for n in lay2.nodes(bug2) if n.depth == 2]
        self.assertEqual([lay2.data[n.off + 3] for n in kids2], [255, 255, 0])
        no_bars = theme()
        lay3 = Layout(no_bars)
        with self.assertRaisesRegex(cp.CompileError, "bars"):
            cp.build(no_bars, dict(DESIGN, bars=True), words=None)
        self.assertEqual(Layout(no_bars).bytes(), lay3.bytes())

    def test_compile_queries_words_checked(self):
        bad = dict(DESIGN, pieces=[{"text": "^d0^", "data": ["SCORER RUNS_ALLOWED_TODAY"]}])
        with self.assertRaisesRegex(cp.CompileError, "RUNS_ALLOWED_TODAY"):
            cp.lang_bytes(fx.make_lang({}, {}), bad, WORDS)
        cp.lang_bytes(fx.make_lang({}, {}), bad, None)      # without the game's words nothing is checked
        self.assertEqual(cp.tokens("SCORER OUTS"), [name_hash("]"), name_hash("OUTS"), name_hash("SCORER"),
                                                    name_hash("[")])
        self.assertEqual(cp.tokens("[ SCORER OUTS ]"), cp.tokens("SCORER OUTS"))
        self.assertEqual(query.text(cp.tokens("BoxScore HITS [ 0 ]"), query.Words.from_list(["BoxScore", "HITS"])),
                         "BoxScore HITS [ 0 ]")
        with self.assertRaisesRegex(cp.CompileError, "replace"):
            cp.build(theme(), dict(DESIGN, replaces="PresFSDueUp"), overlay="PresFSDueUp")

    def test_switches_shaped_like_the_games(self):
        """Every switch starts with a group drawn whatever the look (+0x48), +0x40 points at what that group holds,
        the look count is a u16 and every look is a group: the game misread (and once crashed on) anything else."""
        r, lay, _t = self.built()
        new = lay.find("SMM_Test")
        nodes = lay.nodes(new)
        by = {n.off: n for n in nodes}
        switches = [n for n in nodes if n.kind == 0x1C]
        self.assertEqual(len(switches), 2)
        for sw in switches:
            first = struct.unpack_from("<Q", lay.data, sw.off + 0x48)[0]
            self.assertEqual(struct.unpack_from("<Q", lay.data, sw.off + 0x40)[0], first + 0x50)
            always = by[sw.off + first]
            self.assertEqual((always.kind, always.size), (0x0F, 0x50))
            looks = lay.detail(new, sw)["looks"]
            self.assertEqual(struct.unpack_from("<H", lay.data, sw.off + 0x70)[0], len(looks))
            self.assertTrue(all(by[off].kind == 0x0F for off in looks if off is not None))

    def test_compile_rule_and_motion(self):
        both = dict(DESIGN, pieces=[{"box": [0, 0, 5, 5], "when": {"data": "IG BALLS", "is": "==", "value": 3},
                                     "enter": {"from": [0, 10]}}])
        with self.assertRaisesRegex(cp.CompileError, "rule comes true"):
            cp.build(theme(), both)
        self.assertEqual(cp.rule_query({"all": [{"data": "IG BALLS", "is": "==", "value": 3},
                                                {"data": "IG STRIKES", "is": "==", "value": 2}]}),
                         "IF_Q_ELSE_INT [ QCOMP [ IG BALLS , == , 3 ] , QCOMP [ IG STRIKES , == , 2 ] , 0 ]")
        g = query.Game.from_dict({"balls": 3, "strikes": 2})
        tree = query.parse(cp.tokens(cp.rule_query({"all": [{"data": "IG BALLS", "is": "==", "value": 3},
                                                             {"data": "IG STRIKES", "is": "==", "value": 2}]})),
                           WORDS)
        self.assertEqual(query.answer(tree, g), 1)
        moving = dict(DESIGN, pieces=[{"box": [10, 0, 5, 5], "opacity": 50,
                                       "enter": {"from": [-60, 0], "fade": True, "frames": 20, "delay": 4}}])
        r = cp.build(theme(), moving, words=WORDS)
        lay = Layout(r.nsw)
        new = lay.find("SMM_Test")
        self.assertEqual(lay.animation_count(new), 1)
        anim = lay.animation(new, 0)
        self.assertEqual(anim["frames"], 24)
        props = {prop: keys for _off, prop, keys in anim["tracks"]}
        self.assertEqual(props[0], [(0, -50.0), (4, -50.0), (24, 10.0)])
        self.assertEqual(props[11], [(0, 0.0), (4, 0.0), (24, 128.0)])
        s3 = struct.unpack_from("<Q", lay.data, new.body + 24)[0]
        cmds, root, flags = struct.unpack_from("<QQQ", lay.data, new.body + s3)
        op, _a, _b, target = struct.unpack_from("<HHIQ", lay.data, new.body + cmds)
        self.assertEqual((root, flags >> 16, op, target), (0x90, 1, 0x82A, struct.unpack_from(
            "<Q", lay.data, new.body + 8)[0]))

    def test_compile_refuses_cleanly(self):
        with self.assertRaisesRegex(cp.CompileError, "Game font 38"):
            cp.build(theme(), dict(DESIGN, fonts={"38": "Mine"}))
        cp.build(theme(), dict(DESIGN, fonts={"25": "Mine"}))     # imported fonts go in through the layer (7c)
        with self.assertRaisesRegex(cp.CompileError, "no room"):
            cp.build(theme(), dict(DESIGN, pieces=[{"image": "plate.png", "at": [0, 0, 5, 5]}]))
        r = cp.build(theme(), dict(DESIGN, pieces=[{"image": "plate.png", "at": [0, 0, 5, 5]}]),
                     pictures={"plate.png": "stock_logo"})
        lay = Layout(r.nsw)
        img = [n for n in lay.nodes(lay.find("SMM_Test")) if n.kind == 0x18][0]
        self.assertEqual(lay.detail(lay.find("SMM_Test"), img)["texture"], name_hash("stock_logo"))
        with self.assertRaisesRegex(cp.CompileError, "HOU"):
            cp.build(theme(), dict(DESIGN, team_colors={"HOU": "#eb6e1f"}))

    def test_team_colour_override(self):
        d = dict(DESIGN, team_colors={"HOU": "#eb6e1f"}, pieces=[{"team": "home", "at": [0, 0, 10, 10]}])
        r = cp.build(theme(), d, words=WORDS, clubs={"HOU": 10})
        lay = Layout(r.nsw)
        sc = scene.build(lay, lay.find("Scorebar"), game(), WORDS, lang.Text())
        mine = [n for n in sc["nodes"] if n["key"].startswith(f"{r.asset:08x}:")]
        self.assertIn([0xEB, 0x6E, 0x1F, 255], [n["colour"] for n in mine])

    def test_free_textures(self):
        lay = Layout(theme())
        bug = lay.find("Scorebar")
        free = cp.free_textures(lay, bug)
        # the stock logo is drawn only by a hidden piece; the batter bar's texture is drawn by the ticker too
        self.assertEqual(free, [name_hash("stock_logo")])


class LangRowsTests(unittest.TestCase):
    def test_lang_add_rows_roundtrip(self):
        base = fx.make_lang({5: "OLD"}, {9: ("^d0^", ["SCORER OUTS"])})
        out = lang.add_rows(base, {7: "NEW"}, {3: ("^d0^-^d1^", [cp.tokens("IG BALLS"), cp.tokens("IG STRIKES")])})
        t = lang.read(out)
        self.assertEqual(t.fixed, {5: "OLD", 7: "NEW"})
        self.assertEqual(t.live[9][0], "^d0^")
        self.assertEqual(t.live[3], ("^d0^-^d1^", [cp.tokens("IG BALLS"), cp.tokens("IG STRIKES")]))
        rows = struct.unpack_from("<QQII", out, 0)
        ids = [struct.unpack_from("<Q", out, rows[1] + 24 * i)[0] for i in range(rows[3])]
        self.assertEqual(ids, sorted(ids))
        self.assertEqual(struct.unpack_from("<I", out, 0x18)[0], len(out))

    def test_lang_add_rows_unchanged_without_rows(self):
        once = lang.add_rows(fx.make_lang({5: "A", 6: "A"}, {9: ("^d0^", ["SCORER OUTS"])}), {}, {})
        self.assertEqual(lang.add_rows(once, {}, {}), once)    # the game's layout comes back byte for byte
        with self.assertRaises(lang.LangError):
            lang.add_rows(once, {5: "taken"}, {})
        with self.assertRaises(lang.LangError):
            lang.add_rows(b"short", {}, {})


if __name__ == "__main__":
    unittest.main()


class FixWaveCompileTests(unittest.TestCase):
    """Phase 7b review fixes in the compiler."""

    def test_team_colours_over_rules_and_switches_build(self):
        """C1: a club's own colour copies a tint's pieces, switches and clipping included."""
        rule = {"data": "SCORER OUTS", "is": "==", "value": 1}
        d = dict(DESIGN, team_colors={"HOU": "#ff0000"}, pieces=[{"tint": "home", "at": [0, 0, 40, 40], "group": [
            {"box": [0, 0, 10, 10], "when": rule},
            {"switch": "IG IS_BOTTOM", "looks": [[{"box": [0, 0, 5, 5]}], []]},
            {"group": [{"box": [0, 0, 2, 2]}], "clip": True}]}])
        r = cp.build(theme(), d, words=WORDS, clubs={"HOU": 10})
        lay = Layout(r.nsw)
        new = lay.find("SMM_Test")
        switches = [n for n in lay.nodes(new) if n.kind == 0x1C]
        asked = sorted(query.text(lay.tokens(new, lay.detail(new, n)["query"]), WORDS) for n in switches)
        self.assertEqual(asked.count("QCOMP [ SCORER OUTS , == , 1 ]"), 2)      # the stock look and the club's
        self.assertEqual(asked.count("IG IS_BOTTOM"), 2)
        clipped = [n for n in lay.nodes(new) if n.kind == 0x0F and lay.detail(new, n)["clip"]]
        self.assertEqual(len(clipped), 2)

    def test_entrance_keys_like_the_games(self):
        """I6: one key per frame, alpha easing at +5 (+3 zero), float easing at +3, entry +0xC = its length."""
        for delay in (0, 4):
            d = dict(DESIGN, pieces=[{"box": [10, 0, 5, 5], "enter": {"from": [-60, 0], "frames": 20,
                                                                      "delay": delay}}])
            lay = Layout(cp.build(theme(), d, words=WORDS).nsw)
            new = lay.find("SMM_Test")
            anim = lay.animation(new, 0)
            for _off, _prop, keys in anim["tracks"]:
                frames = [f for f, _v in keys]
                self.assertEqual(frames, sorted(set(frames)), (delay, frames))
            s1 = struct.unpack_from("<Q", lay.data, new.body + 8)[0]
            tracks_at, count, frames, length = struct.unpack_from("<QHHI", lay.data, new.body + s1)
            self.assertEqual(length, frames)
            chans, _node, _f, _l, n = struct.unpack_from("<QQHHH", lay.data, new.body + tracks_at)
            for c in range(n):
                keys_at, _last, kc, prop = struct.unpack_from("<QHBB", lay.data, new.body + chans + 16 * c)
                raw = [bytes(lay.data[new.body + keys_at + 8 * k:new.body + keys_at + 8 * k + 8]) for k in range(kc)]
                if prop == 11:
                    self.assertEqual([b[3] for b in raw], [0] * kc)
                    self.assertEqual([b[5] for b in raw], [6] * (kc - 1) + [1])
                else:
                    self.assertEqual([b[3] for b in raw], [6] * (kc - 1) + [1])

    def test_comparisons_in_the_games_words(self):
        """I7: != is a turned-round ==, >= a turned-round <, <= a turned-round >; the game answers them right."""
        g = query.Game.from_dict({"outs": 2})
        cases = {("!=", 2): 0, ("!=", 1): 1, (">=", 2): 1, (">=", 3): 0, ("<=", 2): 1, ("<=", 1): 0,
                 ("==", 2): 1, (">", 1): 1, ("<", 2): 0}
        for (op, n), want in cases.items():
            q = cp.condition({"data": "SCORER OUTS", "is": op, "value": n})
            for word in ("!=", ">=", "<="):
                self.assertNotIn(f" {word} ", q)
            self.assertEqual(query.answer(query.parse(cp.tokens(q), WORDS), g), want, (op, n, q))
        both = cp.condition({"any": [{"data": "IG BALLS", "is": "==", "value": 3},
                                     {"data": "IG STRIKES", "is": "!=", "value": 2}]})
        self.assertTrue(both.startswith("IF_Q_ELSE_INT [ QCOMP [ IG BALLS , == , 3 ] , 1 , "))


class FixWaveFreeTextureTests(unittest.TestCase):
    def test_texture_shown_elsewhere_is_not_free(self):
        """I5: a copy the hidden scorebug shows, but a visible screen shows too, keeps its textures."""
        root = fx.node(w=1920, h=1080, kids=[
            fx.node(x=1390, y=838, w=473, h=192, kids=[
                fx.node(fx.INSTANCE, 0, 0, 473, 105, asset="Parts\\Plate"),
                fx.node(fx.INSTANCE, 0, 120, 50, 50, asset="Parts\\Badge"),
                fx.node(fx.INSTANCE, 60, 120, 50, 50, asset="Parts\\Only")])])
        bug = fx.asset_body(root, seen="Scorebar")
        ticker = fx.asset_body(fx.node(w=1920, h=1080, kids=[fx.node(fx.INSTANCE, 0, 0, 50, 50,
                                                                     asset="Parts\\Badge")]), seen="Ticker")
        piece = lambda tex, seen: fx.asset_body(fx.node(w=50, h=50, kids=[fx.node(fx.IMAGE, 0, 0, 50, 50,  # noqa
                                                                                  texture=tex)]), seen=seen)
        plate = fx.asset_body(fx.node(w=473, h=105, kids=[fx.node(fx.IMAGE, 0, 0, 473, 105, texture="plate_tex")]),
                              seen="PlatePiece")
        data = fx.make_layout([("PBInterface\\ScoreBar", bug, 0), ("Ticker", ticker, 0), ("Parts\\Plate", plate, 1),
                               ("Parts\\Badge", piece("badge_tex", "BadgePiece"), 1),
                               ("Parts\\Only", piece("only_tex", "OnlyPiece"), 1)])
        lay = Layout(data)
        free = cp.free_textures(lay, lay.find("Scorebar"))
        self.assertIn(name_hash("only_tex"), free)
        self.assertNotIn(name_hash("badge_tex"), free)
