"""Designs in the game-file layer (phase 7b): a design entry builds the layout and the .LANG_EN beside it at Play,
both come back when the mod is switched off; MTSM's own design and board keys stay blocked."""
import json
import unittest

from app import layer, mods
from app.layouts import assh, lang, recipe
from tests.fixtures import PackFixture
from tests.layout_fixture import make_lang
from tests.test_layouts_compile import DESIGN, theme

THEME = "NSW/UI/GAME/THEME1.NSW"
LANG = "NSW/UI/GAME/THEME1.LANG_EN"


class DesignLayer(PackFixture):
    def setUp(self):
        super().setUp()
        self.nsw, self.lang = theme(), make_lang({5: "OLD"}, {})
        for rel, data in ((THEME, self.nsw), (LANG, self.lang)):
            (self.romfs / rel).parent.mkdir(parents=True, exist_ok=True)
            (self.romfs / rel).write_bytes(data)
            with self.tsv.open("ab") as f:
                f.write(f"{len(data)}\t999\t/{rel}\r\n".encode())

    def layout_mod(self, folder, recipes: dict, name=None):
        return self.pack(folder, {n: json.dumps(v).encode() for n, v in recipes.items()},
                         {"name": name or folder}, sub="layouts")

    def run_sync(self, *ids):
        by_id = {m.id: m for m in self.all_mods()}
        layer.sync(self.settings, [by_id[i] for i in ids], lambda line: None)

    def test_layer_builds_design_entry(self):
        self.layout_mod("d", {"design.json": [{"file": THEME, "design": DESIGN}]}, name="My Bug")
        self.assertIsNone(mods.blocked_reason(self.mod("d")))
        parts = layer.layout_parts(self.mod("d"))
        self.assertEqual([rel for rel, _p in parts], [THEME, LANG])
        self.run_sync("d")
        lay = assh.Layout((self.romfs / THEME).read_bytes())
        self.assertIsNotNone(lay.find("SMM_Test"))
        words = lang.read((self.romfs / LANG).read_bytes())
        self.assertEqual(words.fixed[5], "OLD")
        self.assertIn("TOP", words.fixed.values())
        self.assertEqual(len(words.live), 3)
        target = layer.targets([self.mod("d")])
        changes = layer.layout_changes(self.settings, target[THEME.upper()] if THEME.upper() in target else
                                       next(t for t in target.values() if t.rel.upper() == THEME), "d")
        self.assertEqual(changes, [{"name": "design SMM_Test", "note": "in place of the scorebug"}])
        self.run_sync()
        self.assertEqual((self.romfs / THEME).read_bytes(), self.nsw)
        self.assertEqual((self.romfs / LANG).read_bytes(), self.lang)

    def test_design_that_does_not_fit_refuses_play(self):
        card = dict(DESIGN, replaces="PresFSDueUp")
        self.layout_mod("c", {"c.json": [{"file": THEME, "design": card}]}, name="Card")
        before = self.snapshot()
        with self.assertRaises(layer.LayerError) as ctx:
            self.run_sync("c")
        self.assertIn("Card's scorebug design doesn't fit", str(ctx.exception))
        self.assertEqual(self.snapshot(), before)

    def test_mtsm_design_keys_still_blocked(self):
        for entry in ({"file": THEME, "of": "a" * 40, "runs": [[0, "00"]], "designs": [{"name": "x"}],
                       "carriers": ["y"]},
                      {"file": "NSW/STADIUMS/ARZ/SCOREBOARD/ARZ.NSW", "match": "#ffffff", "keep": True}):
            folder = "m" + str(len(entry))
            self.layout_mod(folder, {"m.json": [entry]})
            self.assertEqual(mods.blocked_reason(self.mod(folder)), recipe.MTSM_ENGINE)

    def test_design_entry_checked(self):
        bad = [{"file": THEME, "design": dict(DESIGN, pieces=[{"glow": 1}])},
               {"file": THEME, "design": DESIGN, "asset": "Scorebar"},
               {"file": THEME, "design": DESIGN, "clubs": {"HOU": "ten"}}]
        for entry in bad:
            self.assertIsNone(recipe.kind(entry), entry)
            self.assertTrue(recipe.problem(entry))
        self.assertIn("Piece 1", recipe.problem(bad[0]))
        self.assertEqual(recipe.kind({"file": THEME, "design": DESIGN, "clubs": {"HOU": 10}, "pictures": {}}),
                         "design")


class FixWaveLayerTests(DesignLayer):
    """Phase 7b review fixes in the layer."""

    def test_later_design_on_the_same_overlay_wins(self):
        """I1: a second design (another name, or the same one twice) builds; the scorebug shows the later one."""
        other = dict(DESIGN, name="SMM_Other")
        for second, want in ((other, "SMM_Other"), (DESIGN, "SMM_Test_2")):
            b = recipe.Build(self.nsw, self.nsw, THEME)
            b.apply({"file": THEME, "design": DESIGN}, "a")
            b.apply({"file": THEME, "design": second}, "b")
            lay = assh.Layout(b.bytes())
            bug = lay.find("Scorebar")
            carrier = [n for n in lay.nodes(bug) if n.kind == 0x1E][0]
            self.assertEqual(lay.detail(bug, carrier)["asset"], assh.name_hash(want))
            words = recipe.lang_build(self.lang, [({"file": THEME, "design": DESIGN}, "a"),
                                                  ({"file": THEME, "design": second}, "b")], LANG)
            self.assertEqual(list(lang.read(words).fixed.values()).count("TOP"), 2)

    def test_unexpected_error_in_a_design_is_a_sentence(self):
        """C1's second half: anything unexpected while building a design refuses with a sentence."""
        from unittest import mock
        from app.layouts import compile as cp
        b = recipe.Build(self.nsw, self.nsw, THEME)
        with mock.patch.object(cp, "build", side_effect=AttributeError("boom")):
            with self.assertRaisesRegex(recipe.RecipeError, "doesn't fit"):
                b.apply({"file": THEME, "design": DESIGN}, "a")
        with mock.patch.object(cp, "lang_bytes", side_effect=KeyError("boom")):
            with self.assertRaisesRegex(recipe.RecipeError, "a:"):
                recipe.lang_build(self.lang, [({"file": THEME, "design": DESIGN}, "a")], LANG)

    def test_unknown_query_word_refused_at_play(self):
        """I4: Play checks a design's words against the game's own list and names the mod."""
        from unittest import mock
        from app.layouts import query
        bad = dict(DESIGN, pieces=[{"text": "^d0^", "data": ["SCORER OUTZ"]}])
        self.layout_mod("w", {"w.json": [{"file": THEME, "design": bad}]}, name="Typo Bug")
        words = query.Words.from_list(["SCORER", "OUTS"])
        with mock.patch.object(layer, "_game_words", return_value=words):
            before = self.snapshot()
            with self.assertRaisesRegex(layer.LayerError, "Typo Bug.*OUTZ"):
                layer.check_layout_plan(self.settings, [self.mod("w")])
            self.assertEqual(self.snapshot(), before)
        with mock.patch.object(layer, "_game_words", return_value=None):    # unreadable: built as at save
            layer.check_layout_plan(self.settings, [self.mod("w")])


class FixRound2LayerTests(unittest.TestCase):
    """Phase 7b re-review: N1, N2."""

    def test_design_over_a_whole_file_replacement(self):
        """N1: a design builds on another mod's whole-file layout whose offsets differ from the game's; a later
        design on it still wins."""
        from tests import layout_fixture as fx
        root = fx.node(w=1920, h=1080, kids=[
            fx.node(x=1390, y=838, w=473, h=192, kids=[
                fx.node(fx.IMAGE, 0, 0, 10, 10, texture="extra"),            # shifts every offset after it
                fx.node(fx.INSTANCE, 0, 0, 473, 105, asset="Parts\\Plate")])])
        bug = fx.asset_body(root, seen="Scorebar")
        plate = fx.asset_body(fx.node(w=473, h=105, kids=[fx.node(fx.IMAGE, 0, 0, 473, 105, texture="plate_tex")]),
                              seen="PlatePiece")
        replacement = fx.make_layout([("PBInterface\\ScoreBar", bug, 0), ("Parts\\Plate", plate, 1)])
        b = recipe.Build(replacement, theme(), THEME)
        b.apply({"file": THEME, "design": DESIGN}, "a")
        b.apply({"file": THEME, "design": dict(DESIGN, name="SMM_Later")}, "b")
        lay = assh.Layout(b.bytes())
        bug = lay.find("Scorebar")
        carrier = [n for n in lay.nodes(bug) if n.kind == 0x1E][0]
        self.assertEqual(lay.detail(bug, carrier)["asset"], assh.name_hash("SMM_Later"))

    def test_numbered_names_never_collide(self):
        """N2: designs named X, X and X_2 all build, each with an asset and words of its own."""
        x2 = dict(DESIGN, name="SMM_Test_2")
        entries = [({"file": THEME, "design": DESIGN}, "a"), ({"file": THEME, "design": DESIGN}, "b"),
                   ({"file": THEME, "design": x2}, "c")]
        b = recipe.Build(theme(), theme(), THEME)
        for e, who in entries:
            b.apply(e, who)
        lay = assh.Layout(b.bytes())
        names = [a.hash for a in lay.assets]
        for h in ("SMM_Test", "SMM_Test_2", "SMM_Test_2_2"):
            self.assertIn(assh.name_hash(h), names)
        words = recipe.lang_build(make_lang({}, {}), entries, LANG)
        self.assertEqual(list(lang.read(words).fixed.values()).count("TOP"), 3)
