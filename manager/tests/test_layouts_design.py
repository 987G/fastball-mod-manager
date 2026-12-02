"""Design files (app/layouts/design.py): MTSM's documented design JSON, .mtsbug bundles, colours, starters."""
import json
import unittest

from app.layouts import design

DOC_EXAMPLE = {"name": "MTS_Mine", "size": [700, 46], "pieces": [
    {"box": [0, 0, 700, 46], "color": "#0c0c0c", "opacity": 88},
    {"text": "^d0^", "data": ["AWAY_TEAM TEAM_PROF SHORT_NAME"], "at": [14, 5, 80, 36], "size": 30, "align": "left"},
    {"text": "^d0^", "data": ["SCORER AWAY_SCORE"], "at": [96, 5, 54, 36], "size": 30, "color": "#ffd24a"},
    {"logo": "home", "kind": 2, "at": [640, 3, 40, 40]},
    {"team": "home", "at": [186, 0, 150, 46], "opacity": 70},
    {"switch": "IG IS_BOTTOM", "at": [354, 5, 50, 36], "looks": [
        [{"text": "TOP", "at": [0, 0, 50, 36], "size": 22}],
        [{"text": "BOT", "at": [0, 0, 50, 36], "size": 22}]]},
    {"text": "^d0^ OUT", "data": ["SCORER OUTS"], "at": [584, 5, 104, 36], "size": 26, "align": "right"}]}


class DesignTests(unittest.TestCase):
    def test_check_accepts_doc_example(self):
        d = design.check(DOC_EXAMPLE)
        self.assertEqual(d, DOC_EXAMPLE)
        self.assertIsNot(d, DOC_EXAMPLE)
        self.assertEqual(design.queries(d), ["AWAY_TEAM TEAM_PROF SHORT_NAME", "SCORER AWAY_SCORE", "IG IS_BOTTOM",
                                             "SCORER OUTS"])
        rule = {"text": "CC", "at": [0, 0, 10, 10],
                "when": {"all": [{"data": "TEAM_UI IS_CITY_CONNECT_ACTIVE [ HOME_TEAM_ID ]", "is": "==", "value": 1},
                                 {"data": "SCORER OUTS", "is": ">=", "value": 2}]},
                "enter": {"from": [-60, 0], "fade": True, "frames": 20, "delay": 4}}
        design.check(dict(DOC_EXAMPLE, pieces=[rule], bars=True, team_colors={"HOU": "#eb6e1f", "HOU CC": "#1d2a5e"}))

    def test_check_unknown_key_names_piece(self):
        bad = dict(DOC_EXAMPLE, pieces=[{"group": [{"box": [0, 0, 1, 1]}, {"box": [0, 0, 1, 1], "glow": 3}]}])
        with self.assertRaisesRegex(design.DesignError, r"Piece 1\.2 .*glow"):
            design.check(bad)
        with self.assertRaisesRegex(design.DesignError, "doesn't know: theme"):
            design.check(dict(DOC_EXAMPLE, theme=1))
        with self.assertRaisesRegex(design.DesignError, "only 1 data"):
            design.check(dict(DOC_EXAMPLE, pieces=[{"text": "^d1^", "data": ["IG BALLS"]}]))
        with self.assertRaisesRegex(design.DesignError, "query"):
            design.check(dict(DOC_EXAMPLE, pieces=[{"switch": "IG [ BALLS", "looks": [[]]}]))
        with self.assertRaisesRegex(design.DesignError, "exactly one"):
            design.check(dict(DOC_EXAMPLE, pieces=[{"box": [0, 0, 1, 1], "text": "x"}]))
        with self.assertRaisesRegex(design.DesignError, "team"):
            design.check(dict(DOC_EXAMPLE, pieces=[{"team": "visitors"}]))

    def test_mtsbug_roundtrip(self):
        d = dict(DOC_EXAMPLE, pieces=DOC_EXAMPLE["pieces"] + [{"image": "plate.png", "at": [0, 0, 10, 10]}])
        data = design.bundle(d, {"plate.png": b"\x89PNG fake", "../evil.png": b"x"})
        back, files = design.read_file("x.mtsbug", data)
        self.assertEqual(back, d)
        self.assertEqual(files, {"plate.png": b"\x89PNG fake"})
        self.assertEqual(design.pictures(back), ["plate.png"])
        back2, files2 = design.read_file("x.json", json.dumps(d).encode())
        self.assertEqual((back2, files2), (d, {}))
        with self.assertRaises(design.DesignError):
            design.read_file("x.mtsbug", b"PK not a zip")
        with self.assertRaises(design.DesignError):
            design.read_file("x.json", b"{nope")

    def test_recolour_everywhere(self):
        d = design.check(DOC_EXAMPLE)
        self.assertEqual(design.colours(d)[0]["colour"], "#0c0c0c")
        out = design.recolour(d, "#FFD24A", "#ff0000")
        self.assertEqual(out["pieces"][2]["color"], "#ff0000")
        self.assertEqual(d["pieces"][2]["color"], "#ffd24a")   # the original is left alone
        with self.assertRaises(design.DesignError):
            design.recolour(d, "red", "#ff0000")

    def test_starters_check(self):
        for name, d in list(design.STARTERS.items()) + list(design.CARDS.items()) + [("blank", design.blank())]:
            with self.subTest(name):
                design.check(d)
                self.assertTrue(d["name"].startswith("SMM_"))
        self.assertEqual({d["replaces"] for d in design.CARDS.values()}, {"PresIntroStartingLineup", "PresFSDueUp"})


if __name__ == "__main__":
    unittest.main()


class FixWaveDesignTests(unittest.TestCase):
    """Phase 7b review fixes in design files."""

    def test_pictures_beside_the_design_in_folders(self):
        """I9: a picture named by a path beside the design file (art/plate.png) is read and written in place."""
        import io
        import zipfile
        d = dict(DOC_EXAMPLE, pieces=[{"image": "art/plate.png", "at": [0, 0, 10, 10]}])
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as zf:
            zf.writestr("design.json", json.dumps(d))
            zf.writestr("art/plate.png", b"\x89PNG one")
        back, files = design.read_file("x.mtsbug", buf.getvalue())
        self.assertEqual(files, {"art/plate.png": b"\x89PNG one"})
        self.assertEqual(design.pictures(back), ["art/plate.png"])
        again = zipfile.ZipFile(io.BytesIO(design.bundle(back, files)))
        self.assertIn("art/plate.png", again.namelist())
        for bad in ("../plate.png", "/plate.png", "C:/plate.png", "art/../x.png", "CON.png", "art/aux.png", ".."):
            with self.assertRaises(design.DesignError, msg=bad):
                design.check(dict(DOC_EXAMPLE, pieces=[{"image": bad}]))

    def test_bad_files_are_one_sentence(self):
        """m2: deep JSON, a huge member, and bad member names give a sentence, never a crash."""
        import io
        import zipfile
        for data in (b"[" * 100000, ("{\"a\":" * 50000).encode()):
            with self.assertRaises(design.DesignError):
                design.read_file("x.json", data)
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
            zf.writestr("design.json", b" " * (design.MAX_JSON + 1))
        with self.assertRaisesRegex(design.DesignError, "too big"):
            design.read_file("x.mtsbug", buf.getvalue())
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as zf:
            zf.writestr("design.json", json.dumps(DOC_EXAMPLE))
            zf.writestr("CON.png", b"x")
            zf.writestr("nul", b"x")
        _d, files = design.read_file("x.mtsbug", buf.getvalue())
        self.assertEqual(files, {})

    def test_text_size_capped_and_slots_in_order(self):
        """m3, m4: sizes above what the game's field holds are refused; data has one query per slot, in order."""
        with self.assertRaisesRegex(design.DesignError, "text size"):
            design.check(dict(DOC_EXAMPLE, pieces=[{"text": "x", "size": 256}]))
        design.check(dict(DOC_EXAMPLE, pieces=[{"text": "x", "size": 255}]))
        for text, data in (("^d1^", ["IG BALLS", "IG STRIKES"]), ("^d0^", ["IG BALLS", "IG STRIKES"]),
                           ("^d0^ ^d0^ ^d2^", ["A", "B", "C"])):
            with self.assertRaisesRegex(design.DesignError, "one query for each", msg=text):
                design.check(dict(DOC_EXAMPLE, pieces=[{"text": text, "data": data}]))
        design.check(dict(DOC_EXAMPLE, pieces=[{"text": "^d1^-^d0^", "data": ["A", "B"]}]))


class FixWaveStarterTests(unittest.TestCase):
    def test_lineup_card_shows_the_bat_side(self):
        """m8: the Lineup Card shows the side each batter bats from (SCOREBUG_DATA's HAND_STR query)."""
        qs = design.queries(design.CARDS["Lineup Card"])
        for i in range(design.LINEUP_ROWS):
            self.assertIn(f"HAND_STR [ PLAYER_UI BAT_HAND [ PAUSE_MENU LINEUP [ {i} ] ] , 0 ]", qs)


class FixWaveScreenTextTests(unittest.TestCase):
    """m6, m11: the screen's own words (web/scoreboards.js)."""

    def setUp(self):
        from pathlib import Path
        self.js = (Path(__file__).resolve().parent.parent / "web" / "scoreboards.js").read_text(encoding="utf-8")

    def test_team_colours_say_what_was_not_read(self):
        self.assertIn("couldn't read", self.js)

    def test_rule_words_and_motion_presets_our_own(self):
        self.assertNotIn('"is more than"', self.js)
        self.assertNotIn('"is less than"', self.js)
        self.assertNotIn("up: [0, 40]", self.js)
        self.assertNotIn("One query for each ^dN^", self.js)


class FixRound2DesignTests(unittest.TestCase):
    def test_bundle_holds_design_json(self):
        """I9: our .mtsbug names the design design.json; a bundle with the older <name>.json still opens."""
        import io
        import zipfile
        names = zipfile.ZipFile(io.BytesIO(design.bundle(DOC_EXAMPLE, {}))).namelist()
        self.assertIn("design.json", names)
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as zf:
            zf.writestr("MTS_Mine.json", json.dumps(DOC_EXAMPLE))
        self.assertEqual(design.read_file("old.mtsbug", buf.getvalue())[0], DOC_EXAMPLE)

    def test_tests_compile_without_warnings(self):
        """N4: no test module has a string with a backslash that isn't an escape."""
        import ast
        import warnings
        from pathlib import Path
        for path in sorted(Path(__file__).parent.glob("test_*.py")):
            with warnings.catch_warnings():
                warnings.simplefilter("error", SyntaxWarning)
                ast.parse(path.read_text(encoding="utf-8"), str(path))
