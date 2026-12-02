"""SHOW CHANGES in plain words: rows joined into short lines, raw paths kept for hover, and the sentence for what a
mod changes beyond its listed files."""
import tempfile
import unittest
from pathlib import Path

from app import mods, plainchanges


def layout(path, *names, **kw):
    return dict({"path": path, "kind": "layout", "merged": False, "wins_over": [], "loses_to": [],
                 "changes": [{"name": n, "note": "every matching piece"} for n in names]}, **kw)


class LinesTests(unittest.TestCase):
    def test_all_four_scorebug_styles_recoloured_is_one_line(self):
        rows = [layout(f"NSW/UI/GAME/THEME{n}.NSW", "recoloured Scorebar") for n in (1, 2, 3, 4)]
        out = plainchanges.lines(rows)
        self.assertEqual([l["text"] for l in out], ["Scorebug, all 4 styles: new colours"])
        self.assertIn("NSW/UI/GAME/THEME3.NSW", out[0]["title"])        # raw paths on hover, for modders
        self.assertIn("recoloured Scorebar: every matching piece", out[0]["title"])
        self.assertEqual((out[0]["contest"], out[0]["warn"]), ("", False))

    def test_some_styles_moved_and_resized(self):
        rows = [layout(f"NSW/UI/GAME/THEME{n}.NSW", "moved Scorebar", "scaled Scorebar") for n in (1, 3)]
        self.assertEqual([l["text"] for l in plainchanges.lines(rows)],
                         ["Scorebug, styles 1 and 3: moved and resized"])
        one = plainchanges.lines([layout("NSW/UI/GAME/THEMEMOMENTS.NSW", "design Slate")])
        self.assertEqual(one[0]["text"], "Scorebug for big moments: new design")

    def test_ball_pictures_count_what_goes_in(self):
        pics = [{"name": n, "note": "same size"} for n in ("ball-color", "ball_hs-color", "ball_milb-color",
                                                          "ball_mlb-color", "ballhr-color")]
        row = {"path": "NSW/OBJECTS/BALL/BALLTEXTURES.TEX", "kind": "texture", "merged": False,
               "wins_over": [], "loses_to": [], "textures": pics}
        out = plainchanges.lines([row])
        self.assertEqual(out[0]["text"], "Ball pictures: 5 replaced")
        self.assertIn("ball_hs-color: same size", out[0]["title"])

    def test_pictures_that_cant_be_used_are_a_warning(self):
        row = {"path": "NSW/UNIFORMS/UNIFORM.TEX", "kind": "texture", "merged": False, "wins_over": [],
               "loses_to": [], "textures": [{"name": "a-color", "note": "same size"},
                                            {"name": "a-normal", "note": plainchanges.NORMAL_NOTE},
                                            {"name": "zz", "note": "not in this pack"}]}
        line = plainchanges.lines([row])[0]
        self.assertEqual(line["text"], "Uniform pictures: 1 replaced")
        self.assertTrue(line["warn"])
        self.assertEqual(line["notes"], ["1 picture can't be used: zz"])

    def test_whole_files_are_counted_by_kind_and_contests_named(self):
        rows = [{"path": p, "kind": "Stadiums", "merged": False, "wins_over": ["Old Park"], "loses_to": []}
                for p in ("NSW/STADIUMS/ARZ/A.BIN", "NSW/STADIUMS/ARZ/B.BIN")]
        line = plainchanges.lines(rows)[0]
        self.assertEqual((line["text"], line["contest"], line["warn"]),
                         ("Stadiums: 2 files replaced", "wins over Old Park", False))
        lost = plainchanges.lines([dict(rows[0], wins_over=[], loses_to=["Big Pack"])])[0]
        self.assertEqual((lost["contest"], lost["warn"]), ("Big Pack changes some of it too and wins there", True))

    def test_rosters_keep_their_teams_and_notes(self):
        row = {"path": "rosters/real.json", "kind": "roster", "merged": False, "wins_over": [], "loses_to": [],
               "teams": [{"team": "New York Yankees", "players": 25, "replace": True}],
               "notes": ["2 players were clamped."]}
        line = plainchanges.lines([row])[0]
        self.assertEqual(line["text"], "Rosters (real.json): 1 team")
        self.assertEqual(line["sub"], ["New York Yankees: 25 players, the rest go to free agency"])
        self.assertEqual((line["notes"], line["warn"]), (["2 players were clamped."], True))

    def test_odd_rows_never_raise(self):
        out = plainchanges.lines([{"path": "x"}, {"path": "a.TEX", "kind": "texture", "textures": [{}, "junk"]},
                                  {"kind": "roster", "teams": [{}, 3]}, {"path": "L.NSW", "kind": "layout",
                                                                         "changes": [{}, None]}])
        self.assertEqual(len(out), 4)

    def test_a_pack_whose_pictures_all_fail_says_nothing_replaced(self):
        row = {"path": "NSW/OBJECTS/BALLTEXTURES.TEX", "kind": "texture", "textures": [{"name": "zz",
                                                                                       "note": "not in this pack"}]}
        line = plainchanges.lines([row])[0]
        self.assertEqual(line["text"], "Ball pictures: nothing replaced")
        self.assertTrue(line["warn"])

    def test_sounds_and_fonts(self):
        bank = layout("NSW/AUDIO/CROWD.BNK")
        bank["changes"] = [{"name": "cheer 1", "note": "this mod's sound"}, {"name": "cheer 2", "note": "x"}]
        self.assertEqual(plainchanges.lines([bank])[0]["text"], "Sounds: 2 sounds replaced")
        font = layout("NSW/UI/FONTS/FONTS.NSW", "game font 3")
        self.assertEqual(plainchanges.lines([font])[0]["text"], "Fonts: new fonts")


def mod(**kw):
    base = dict(id="m", name="M", description="", folder=Path(tempfile.gettempdir()) / "m", art="", files=None,
                runtime=None, server=None, profile=None, order=0)
    return mods.Mod(**dict(base, **kw))


class NoteTests(unittest.TestCase):
    def test_code_only_mod(self):
        self.assertEqual(plainchanges.note(mod(patches=Path("p.txt")), False),
                         "This mod changes the game's code, not its files.")
        self.assertEqual(plainchanges.note(mod(code=Path("code")), False),
                         "This mod changes the game's code, not its files.")

    def test_own_installer_mod_lists_what_it_touches(self):
        steps = {"install": ["x"]}
        self.assertEqual(plainchanges.note(mod(files=steps), False),
                         "Its own installer changes game files when you Play.")
        self.assertEqual(plainchanges.note(mod(files=steps, touches=["A/B.NSW"], patches=Path("p")), False),
                         "Its own installer changes game files when you Play (A/B.NSW). "
                         "It also changes the game's code.")

    def test_file_mod_with_code_and_plain_file_mod(self):
        self.assertEqual(plainchanges.note(mod(textures=Path("t"), patches=Path("p")), True),
                         "It also changes the game's code.")
        self.assertIsNone(plainchanges.note(mod(textures=Path("t")), True))

    def test_only_a_mod_that_changes_nothing_says_nothing(self):
        self.assertEqual(plainchanges.note(mod(), False), "This mod changes nothing in the game.")
        self.assertEqual(plainchanges.note(mod(textures=Path("t")), False),
                         "This mod has nothing for the game's files in it yet, so it changes nothing.")


if __name__ == "__main__":
    unittest.main()
