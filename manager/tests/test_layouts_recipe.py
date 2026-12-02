"""Layout recipes (MTSM's layouts/*.json): which entries the manager can carry out, the sentences that block the
rest, and carrying out saved styles (of + runs, clones) and moves (asset + x / y / scale). Synthetic layouts from
tests/layout_fixture.py; no game data."""
import hashlib
import json
import struct
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from app.layouts import assh, recipe
from tests.layout_fixture import IMAGE, INSTANCE, asset_body, make_layout, node, scorebug

THEME = "NSW/UI/GAME/THEME1.NSW"


def frame_xy(data: bytes, name="Scorebar"):
    lay = assh.Layout(data)
    f = lay.frame(lay.find(name))
    return f.x, f.y


def frame_x_keys(data: bytes):
    lay = assh.Layout(data)
    a = lay.find("Scorebar")
    f = lay.frame(a)
    return [struct.unpack_from("<f", data, at + 8 * i + 4)[0]
            for prop, at, n in lay.channels(a)[f.off] if prop == 0 for i in range(n)]


def style_of(original: bytes, runs, clones=None) -> dict:
    entry = {"file": THEME, "of": hashlib.sha1(original).hexdigest(), "runs": runs}
    if clones:
        entry["clones"] = clones
    return entry


class Entries(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name) / "layouts"
        self.folder.mkdir()

    def write(self, name, value, raw=None):
        (self.folder / name).write_text(raw if raw is not None else json.dumps(value), encoding="utf-8")

    def test_reads_bom_json_list(self):
        (self.folder / "a.json").write_bytes(b"\xef\xbb\xbf" + json.dumps([{"file": THEME, "asset": "Scorebar",
                                                                            "x": 40}]).encode())
        self.assertEqual(recipe.read(self.folder / "a.json"), [{"file": THEME, "asset": "Scorebar", "x": 40}])
        self.assertIsNone(recipe.blocked(self.folder))

    def test_unreadable_files_block(self):
        for raw in ("{not json", json.dumps({"file": THEME}), json.dumps([1, 2]), json.dumps("x")):
            self.write("bad.json", None, raw)
            self.assertEqual(recipe.blocked(self.folder),
                             "This mod has a screen layout file the manager can't read: layouts/bad.json.")
            with self.assertRaises(recipe.RecipeError):
                recipe.read(self.folder / "bad.json")

    def test_unsupported_kinds_block(self):
        sha = "a" * 40
        cases = [
            {"file": THEME, "pieces": [{"texture": "esl", "opacity": 0}]},   # a restyle names no asset
            {"file": THEME, "asset": "Scorebar", "text": {"size": "huge"}},
            {"file": THEME, "asset": "Scorebar", "colours": [{"from": "#cecece"}]},
            {"file": "NSW/STADIUMS/ARZ/SCOREBOARD/ARZ.NSW", "match": ["#ffffff"], "keep": True},
            {"file": THEME, "of": sha, "runs": [[0, "00"]], "designs": [{"name": "x"}]},
            {"file": THEME, "runs": [[0, "00"]]},                              # a style without "of"
            {"file": THEME, "of": "nothex", "runs": [[0, "00"]]},
            {"file": THEME, "of": sha, "runs": [[0, "0"]]},                    # odd hex
            {"file": THEME, "of": sha, "runs": [["10", "00"]]},
            {"file": THEME, "of": sha, "runs": [[0, "00"]], "clones": [["xyz", "Name"]]},
            {"file": "NSW/UI/GAME/THEME1.TEX", "asset": "Scorebar", "x": 1},   # not a layout
            {"file": "../THEME1.NSW", "asset": "Scorebar", "x": 1},
            {"file": "C:/THEME1.NSW", "asset": "Scorebar", "x": 1},
            {"file": THEME, "asset": "Scorebar", "x": "40"},
            {"file": THEME, "asset": "Scorebar", "scale": True},
            {"file": THEME, "asset": "", "x": 1},
            {"file": THEME},                                                   # nothing to do
            {"asset": "Scorebar", "x": 1},
            {"file": THEME, "asset": "Scorebar"},                              # an asset and no move
            {"file": THEME, "asset": "Scorebar", "pieces": []},
            {"file": THEME, "of": sha, "clones": [["8000abcd", "Copy"]]},     # copies and no runs
            {"file": THEME, "of": sha, "runs": [], "clones": [["8000abcd", "Copy"]]},
            {"file": THEME, "asset": "Scorebar", "x": 1, "clones": [["8000abcd", "Copy"]]},
            {"file": THEME, "asset": "Scorebar", "x": 1e39},                   # numbers out of range
            {"file": THEME, "asset": "Scorebar", "y": -10000.5},
            {"file": THEME, "asset": "Scorebar", "scale": 1e307},
            {"file": THEME, "asset": "Scorebar", "scale": 8.01},
            {"file": THEME, "asset": "Scorebar", "scale": 0},
            {"file": THEME, "asset": "Scorebar", "scale": -1},
        ]
        for entry in cases:
            self.assertIsNone(recipe.kind(entry), entry)
            self.write("s.json", [{"file": THEME, "asset": "Scorebar", "x": 40}, entry])
            engine = any(entry.get(k) for k in recipe.ENGINE)   # MTSM's designer or board matching (7b)
            scale = "scale" in entry and entry.get("scale") is not True
            self.assertEqual(recipe.blocked(self.folder),
                             recipe.MTSM_ENGINE if engine else recipe.BAD_SCALE if scale else
                             "This mod's screen layouts restyle the scorebug in ways the manager can't do yet.",
                             entry)

    def test_scale_outside_its_range_says_so(self):
        """SCALE goes from 0.25 to 4: anything else (and NaN) is refused with one sentence about the number."""
        self.assertEqual(recipe.BAD_SCALE, "This mod's scorebug SCALE must be a number from 0.25 to 4.")
        for bad in (0, -1, 9, 0.01, 0.24, 4.01, float("nan"), float("inf")):
            with self.subTest(scale=bad):
                self.assertEqual(recipe.problem({"file": THEME, "asset": "Scorebar", "scale": bad}),
                                 recipe.BAD_SCALE)
        for good in (0.25, 1, 2.5, 4):
            self.assertIsNone(recipe.problem({"file": THEME, "asset": "Scorebar", "scale": good}))

    def test_kinds_and_ignored_keys(self):
        sha = "b" * 40
        # phase 7a: restyles are carried out (tests/test_layouts_edits.py)
        self.assertEqual(recipe.kind({"file": THEME, "asset": "Scorebar", "pieces": [{"texture": "esl", "opacity": 0}],
                                      "text": {"size": "x1.2"}, "colours": [{"from": "#cecece", "to": "#18202e"}]}),
                         "pieces+colours+text")
        self.assertEqual(recipe.kind({"file": THEME, "asset": "Scorebar", "x": 40, "y": 838.5, "scale": 1}), "move")
        self.assertEqual(recipe.kind({"file": "/nsw/ui/game/theme1.nsw", "of": sha, "runs": [[1, "ab"]]}), "style")
        self.assertEqual(recipe.kind({"file": THEME, "of": sha, "runs": [[1, "ab"]], "asset": "Scorebar",
                                      "x": 3}), "style+move")
        # what MTSM itself ignores is ignored here too: empty edit lists, keep without match, carriers without
        # designs, keys it doesn't know
        self.assertEqual(recipe.kind({"file": THEME, "asset": "Scorebar", "x": 1, "pieces": [], "text": {},
                                      "colours": [], "keep": True, "note": "mine"}), "move")
        self.assertEqual(recipe.kind({"file": THEME, "of": sha, "runs": [[1, "ab"]], "carriers": ["a"],
                                      "designs": []}), "style")
        self.assertEqual(recipe.target({"file": "/nsw/ui/game/theme1.nsw"}), THEME)
        # the edges of the ranges are allowed
        self.assertEqual(recipe.kind({"file": THEME, "asset": "Scorebar", "x": 10000, "y": -10000, "scale": 4}),
                         "move")
        self.assertEqual(recipe.kind({"file": THEME, "asset": "Scorebar", "scale": 0.25}), "move")
        self.assertEqual(recipe.kind({"file": THEME, "of": sha, "runs": [[1, "ab"]], "clones": []}), "style")

    def test_too_many_copies_block(self):
        sha = "b" * 40
        clones = [[f"{0x80000000 + i:08x}", f"Copy{i}"] for i in range(65)]
        entry = {"file": THEME, "of": sha, "runs": [[1, "ab"]], "clones": clones}
        self.assertEqual(recipe.problem(entry), recipe.TOO_MANY)
        self.write("s.json", [entry])
        self.assertEqual(recipe.blocked(self.folder),
                         "This mod's scorebug style makes more than 64 copies of scorebug pieces, more than the "
                         "manager can handle.")
        entry["clones"] = clones[:64]
        self.assertIsNone(recipe.problem(entry))
        self.assertIsNone(recipe.blocked(self.folder.parent / "nowhere"))
        build = recipe.Build(scorebug(), scorebug(), THEME)
        with self.assertRaises(recipe.RecipeError) as caught:
            build.apply(dict(entry, clones=clones), "Many")
        self.assertEqual(str(caught.exception), f"Many: {recipe.TOO_MANY}")

    def test_describe(self):
        self.assertEqual(recipe.describe({"file": THEME, "of": "c" * 40, "runs": [[1, "ab"]]}), ["style"])
        self.assertEqual(recipe.describe({"file": THEME, "asset": "Scorebar", "x": 1}), ["moved Scorebar"])
        self.assertEqual(recipe.describe({"file": THEME, "asset": "Scorebar", "scale": 1.2}), ["scaled Scorebar"])
        self.assertEqual(recipe.describe({"file": THEME, "of": "c" * 40, "runs": [[1, "ab"]], "asset": "Scorebar",
                                          "y": 3, "scale": 2}), ["style", "moved Scorebar", "scaled Scorebar"])

    def test_files_in_name_order(self):
        for name in ("b.json", "A.json", "c.JSON", "notes.txt"):
            self.write(name, [])
        (self.folder / "sub").mkdir()
        self.write("sub/z.json", [])
        self.assertEqual([p.name for p in recipe.files(self.folder)], ["A.json", "b.json", "c.JSON"])


class Carrying(unittest.TestCase):
    def setUp(self):
        self.original = scorebug()

    def test_move_entry_moves_frame(self):
        build = recipe.Build(self.original, self.original, THEME)
        build.apply({"file": THEME, "asset": "Scorebar", "x": 40, "y": 838}, "Bottom Left")
        out = build.bytes()
        self.assertEqual(frame_xy(out), (40.0, 838.0))
        self.assertEqual(frame_x_keys(out), [-560.0, 40.0])
        self.assertEqual(len(out), len(self.original))

    def test_style_entry_applies_runs_on_original(self):
        lay = assh.Layout(self.original)
        f = lay.frame(lay.find("Scorebar"))
        start = recipe.Build(self.original, self.original, THEME)
        start.apply({"file": THEME, "asset": "Scorebar", "x": 5}, "Earlier")   # an earlier move is undone
        start.apply(style_of(self.original, [[f.off, "11223344"]]), "Style")
        out = start.bytes()
        self.assertEqual(out[f.off:f.off + 4], bytes.fromhex("11223344"))
        self.assertEqual(frame_xy(out), (1390.0, 838.0))
        self.assertEqual(out[f.off + 4:], self.original[f.off + 4:])

    def test_style_on_wrong_original_refuses(self):
        other = bytearray(self.original)
        other[-1] ^= 1
        build = recipe.Build(self.original, bytes(other), THEME)
        with self.assertRaises(recipe.RecipeError) as caught:
            build.apply(style_of(self.original, [[16, "00"]]), "Glass Bar")
        self.assertEqual(str(caught.exception), "Glass Bar's scorebug style was made for another version of the "
                                                f"game's {THEME}, so nothing was changed. Switch Glass Bar off to "
                                                "play.")
        build = recipe.Build(self.original, self.original, THEME)
        with self.assertRaises(recipe.RecipeError) as caught:
            build.apply(style_of(self.original, [[len(self.original), "00"]]), "Glass Bar")
        self.assertEqual(str(caught.exception), f"Glass Bar's scorebug style doesn't fit the game's {THEME}, so "
                                                "nothing was changed. Switch Glass Bar off to play.")

    def test_style_with_clones(self):
        ticker = assh.Layout(self.original).find("BottomTicker").hash
        lay = assh.Layout(self.original)
        lay.clone(ticker, "MTS_Ticker_Mirrored")
        made = lay.bytes()
        f = lay.frame(lay.by_hash[assh.name_hash("MTS_Ticker_Mirrored")])
        build = recipe.Build(self.original, self.original, THEME)
        build.apply(style_of(self.original, [[f.off + 8, "0000a040"]], [[f"{ticker:08x}", "MTS_Ticker_Mirrored"]]),
                    "Split")
        out = build.bytes()
        self.assertEqual(len(out), len(made))
        self.assertEqual(frame_xy(out, "MTS_Ticker_Mirrored"), (0.0, 5.0))
        self.assertEqual(out[:f.off + 8], made[:f.off + 8])
        build = recipe.Build(self.original, self.original, THEME)
        with self.assertRaises(recipe.RecipeError):
            build.apply(style_of(self.original, [[0, "49"]], [["80001234", "X"]]), "Split")

    def test_style_then_move_in_one_entry(self):
        build = recipe.Build(self.original, self.original, THEME)
        entry = dict(style_of(self.original, [[0x40, "00"]]), asset="Scorebar", x=40, y=900)
        build.apply(entry, "Both")
        self.assertEqual(frame_xy(build.bytes()), (40.0, 900.0))

    def test_two_moves_same_asset_last_wins(self):
        build = recipe.Build(self.original, self.original, THEME)
        build.apply({"file": THEME, "asset": "Scorebar", "x": 100, "y": 10}, "A")
        build.apply({"file": THEME, "asset": "Scorebar", "x": 40}, "B")
        out = build.bytes()
        self.assertEqual(frame_xy(out), (40.0, 10.0))
        self.assertEqual(frame_x_keys(out), [-560.0, 40.0])

    def test_scale(self):
        build = recipe.Build(self.original, self.original, THEME)
        build.apply({"file": THEME, "asset": "Scorebar", "scale": 0.5}, "A")
        lay = assh.Layout(build.bytes())
        f = lay.frame(lay.find("Scorebar"))
        self.assertEqual(struct.unpack_from("<HH", lay.data, f.off + 0x22), (128, 128))   # the game ignores it
        self.assertEqual((f.x, f.y, f.w, f.h), (1390.0, 838.0, 236.5, 96.0))             # the overlay itself scaled

    def test_scale_then_another_mods_move_both_apply(self):
        """A scaled overlay keeps its name: a later mod's move finds it, and so does a fresh read of the result."""
        build = recipe.Build(self.original, self.original, THEME)
        build.apply({"file": THEME, "asset": "Scorebar", "scale": 2}, "A")
        build.apply({"file": THEME, "asset": "Scorebar", "x": 40, "y": 10}, "B")
        lay = assh.Layout(build.bytes())
        f = lay.frame(lay.find("Scorebar"))
        self.assertEqual((f.x, f.y, f.w, f.h), (40.0, 10.0, 946.0, 384.0))

    def test_scale_that_pushes_pieces_past_the_reader_refuses(self):
        """A piece that SCALE would put past the place the manager can still read (20,000) refuses the entry with
        one sentence and changes nothing, instead of the piece silently going missing."""
        far = assh.Layout(self.original)
        bug = far.find("Scorebar")
        piece = far.nodes(bug)[2]
        struct.pack_into("<f", far.data, piece.off + 4, 6000.0)
        start = far.bytes()
        build = recipe.Build(start, start, THEME)
        with self.assertRaises(recipe.RecipeError) as caught:
            build.apply({"file": THEME, "asset": "Scorebar", "scale": 4}, "Huge")
        self.assertEqual(str(caught.exception), f"Huge's SCALE of 4 makes Scorebar too big for the game's {THEME}, "
                                                "so nothing was changed. Switch Huge off to play.")
        self.assertEqual(build.bytes(), start)
        # the overlay's own place is kept, so a far-placed overlay at the top scale is fine
        placed = recipe.Build(self.original, self.original, THEME)
        placed.apply({"file": THEME, "asset": "Scorebar", "x": 9000, "y": 9000, "scale": 4}, "Corner")
        lay = assh.Layout(placed.bytes())
        self.assertEqual(len(lay.nodes(lay.find("Scorebar"))), len(far.nodes(far.find("Scorebar"))))

    def test_old_name_of_an_overlay_still_works(self):
        """An entry naming an overlay by the name read before (the first name-like word in its body, as Mod the Show
        Manager shows it) still finds it: on its own, after a SCALE of it, after a style and after a design."""
        junk = struct.unpack("<f", b"Junk")[0]
        frame = node(x=100, y=200, w=400, h=100, kids=[node(IMAGE, 10, 10, 50, 20),
                                                       node(INSTANCE, 300, 0, 80, 80, asset="Parts/P")])
        bug = asset_body(node(w=1920, h=1080, kids=[frame, node(IMAGE, junk, 0, 1, 1)]), seen="Real")
        piece = asset_body(node(w=80, h=80, kids=[node(IMAGE, 8, 8, 64, 64)]), seen="SharedPiece")
        start = make_layout([("PB/Real", bug, 0), ("Parts/P", piece, 1)])
        self.assertEqual(assh.Layout(start).find("Junk").seen, "Real")
        build = recipe.Build(start, start, THEME)
        build.apply({"file": THEME, "asset": "Junk", "x": 40}, "Old")
        build.apply({"file": THEME, "asset": "Real", "scale": 2}, "New")
        build.apply({"file": THEME, "asset": "Junk", "y": 5}, "Old2")
        lay = assh.Layout(build.bytes(), aliases=build.aliases)
        f = lay.frame(lay.find("Junk"))
        self.assertEqual((f.x, f.y, f.w), (40.0, 5.0, 800.0))
        style = recipe.Build(start, start, THEME)
        style.apply({"file": THEME, "of": recipe.sha1(start), "runs": [[0x20, start[0x20:0x21].hex()]]}, "Style")
        style.apply({"file": THEME, "asset": "Junk", "x": 7}, "After")
        self.assertEqual(assh.Layout(style.bytes(), aliases=style.aliases).frame(
            assh.Layout(style.bytes(), aliases=style.aliases).find("Junk")).x, 7.0)

    def test_design_keeps_the_copy_count(self):
        """The scaled copies already in a file still count against the cap after a design rebuilds the layout."""
        from tests.test_layouts_compile import DESIGN, theme as compile_theme
        original = compile_theme()
        b = recipe.Build(original, original, THEME)
        b.apply({"file": THEME, "asset": "Scorebar", "scale": 2}, "A")
        made = list(b.lay.copies)
        self.assertTrue(made)
        b.apply({"file": THEME, "design": DESIGN}, "D")
        self.assertEqual(b.lay.copies, made)

    def test_scale_with_too_many_shared_pieces_refuses(self):
        """SCALE copies each shared piece the overlay shows; more than MAX_SCALED_COPIES in one file refuses the entry
        with one sentence and changes nothing."""
        pieces = [(f"Parts/P{i}", asset_body(node(w=10, h=10, kids=[node(IMAGE, 1, 1, 8, 8)]), seen=f"Piece{i}"), 1)
                  for i in range(5)]
        frame = node(x=100, y=200, w=400, h=100,
                     kids=[node(INSTANCE, 10 * i, 0, 10, 10, asset=f"Parts/P{i}") for i in range(5)])
        bug = asset_body(node(w=1920, h=1080, kids=[frame]), seen="Scorebar")
        start = make_layout([("PBInterface/ScoreBar", bug, 0)] + pieces)
        build = recipe.Build(start, start, THEME)
        with mock.patch.object(assh, "MAX_SCALED_COPIES", 4):
            with self.assertRaises(recipe.RecipeError) as caught:
                build.apply({"file": THEME, "asset": "Scorebar", "scale": 2}, "Many")
        self.assertEqual(str(caught.exception), f"Many's SCALE would copy more shared scorebug pieces than the manager "
                                                f"allows in {THEME}, so nothing was changed. Switch Many off to play.")
        self.assertEqual(build.bytes(), start)
        build.apply({"file": THEME, "asset": "Scorebar", "scale": 2}, "Fine")          # 5 under the real cap
        self.assertEqual(len(assh.Layout(build.bytes()).assets), 11)

    def test_unknown_asset_refuses(self):
        build = recipe.Build(self.original, self.original, THEME)
        for name in ("Nowhere", "SharedPiece"):   # missing, and one with no piece to move
            with self.assertRaises(recipe.RecipeError) as caught:
                build.apply({"file": THEME, "asset": name, "x": 1}, "Mover")
            self.assertEqual(str(caught.exception), f"Mover moves {name}, which the game's {THEME} does not have, "
                                                    "so nothing was changed. Switch Mover off to play.")

    def test_out_of_range_numbers_refuse_without_raw_errors(self):
        build = recipe.Build(self.original, self.original, THEME)
        for entry, why in (({"file": THEME, "asset": "Scorebar", "x": 1e39}, recipe.UNSUPPORTED),
                           ({"file": THEME, "asset": "Scorebar", "scale": 1e307}, recipe.BAD_SCALE)):
            with self.assertRaises(recipe.RecipeError) as caught:
                build.apply(entry, "Far")
            self.assertEqual(str(caught.exception), f"Far: {why}")
        self.assertEqual(build.bytes(), self.original)

    def test_raw_errors_become_one_sentence(self):
        move = {"file": THEME, "asset": "Scorebar", "x": 40}
        moved = (f"Odd's move of Scorebar doesn't fit the game's {THEME}, so nothing was changed. Switch Odd off to "
                 "play.")
        for where, err in (("frame", struct.error("unpack_from requires a buffer")), ("move", OverflowError("x")),
                           ("resize_overlay", ValueError("x")), ("find", assh.LayoutError("x"))):
            with self.subTest(where=where), mock.patch.object(assh.Layout, where, side_effect=err):
                build = recipe.Build(self.original, self.original, THEME)
                with self.assertRaises(recipe.RecipeError) as caught:
                    build.apply(dict(move, scale=2) if where == "resize_overlay" else move, "Odd")
                self.assertEqual(str(caught.exception), moved)
        with mock.patch.object(assh.Layout, "apply_runs", side_effect=struct.error("x")):
            build = recipe.Build(self.original, self.original, THEME)
            with self.assertRaises(recipe.RecipeError) as caught:
                build.apply(style_of(self.original, [[16, "00"]]), "Odd")
            self.assertEqual(str(caught.exception), f"Odd's scorebug style doesn't fit the game's {THEME}, so "
                                                    "nothing was changed. Switch Odd off to play.")
        for err in (struct.error("x"), OverflowError("x"), ValueError("x")):
            with mock.patch.object(assh, "_read_directory", side_effect=err):
                with self.assertRaises(recipe.RecipeError) as caught:
                    recipe.Build(self.original, self.original, THEME)
            self.assertEqual(str(caught.exception), f"{THEME} is not a screen layout the manager can read, so "
                                                    "nothing was changed.")

    def test_animation_work_is_capped(self):
        lay = assh.Layout(self.original)
        a = lay.find("Scorebar")
        lay.channels(a)
        spent = lay.work
        self.assertGreater(spent, 0)
        lay.channels(a)
        self.assertEqual(lay.work, spent)   # read once per asset
        with mock.patch.object(assh, "_MAX_WORK", spent):
            fresh = assh.Layout(self.original)
            fresh.channels(fresh.find("Scorebar"))   # exactly the budget is fine
            with self.assertRaises(assh.LayoutError) as caught:
                fresh.move(fresh.find("Scorebar"), fresh.frame(fresh.find("Scorebar")), 40, None)
            self.assertEqual(str(caught.exception), "This screen layout has more animation than the manager can "
                                                    "handle.")
            build = recipe.Build(self.original, self.original, THEME)
            with self.assertRaises(recipe.RecipeError) as caught:
                build.apply({"file": THEME, "asset": "Scorebar", "x": 40}, "Busy")
            self.assertEqual(str(caught.exception), f"Busy's move of Scorebar doesn't fit the game's {THEME}, so "
                                                    "nothing was changed. Switch Busy off to play.")

    def test_unreadable_start_refuses(self):
        with self.assertRaises(recipe.RecipeError) as caught:
            recipe.Build(b"not a layout", self.original, THEME)
        self.assertEqual(str(caught.exception), f"{THEME} is not a screen layout the manager can read, so nothing "
                                                "was changed.")


if __name__ == "__main__":
    unittest.main()
