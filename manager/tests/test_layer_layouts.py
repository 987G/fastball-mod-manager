"""Layout recipes in the game-file layer: a mod's layouts/*.json moves and saved styles are carried out on the game's
.NSW layout at Play, come out again when the mod is switched off, and every check is made before anything in the
game changes. Synthetic layouts from tests/layout_fixture.py; no game data."""
import hashlib
import json
from pathlib import Path
from unittest import mock

from app import applier, launcher, layer, mods, server
from app.layouts import assh, recipe
from tests.fixtures import PackFixture
from tests.layout_fixture import scorebug

THEME = "NSW/UI/GAME/THEME1.NSW"


def frame_xy(data: bytes, name="Scorebar"):
    lay = assh.Layout(data)
    f = lay.frame(lay.find(name))
    return f.x, f.y


class LayoutLayer(PackFixture):
    def setUp(self):
        super().setUp()
        self.original = scorebug()
        (self.romfs / THEME).parent.mkdir(parents=True, exist_ok=True)
        (self.romfs / THEME).write_bytes(self.original)
        with self.tsv.open("ab") as f:
            f.write(f"{len(self.original)}\t999\t/{THEME}\r\n".encode())
        lay = assh.Layout(self.original)
        self.frame_off = lay.frame(lay.find("Scorebar")).off

    # helpers -------------------------------------------------------------------------------------------------------
    def layout_mod(self, folder, recipes: dict, name=None):
        """A mod whose layouts folder holds {file name: list of entries}."""
        return self.pack(folder, {n: json.dumps(v).encode() for n, v in recipes.items()},
                         {"name": name or folder}, sub="layouts")

    def style(self, runs, of=None):
        return {"file": THEME, "of": of or hashlib.sha1(self.original).hexdigest(), "runs": runs}

    def wanted(self, *ids):
        by_id = {m.id: m for m in self.all_mods()}
        return [by_id[i] for i in ids]

    def run_sync(self, *ids):
        layer.sync(self.settings, self.wanted(*ids), lambda line: None)

    def layout_now(self) -> bytes:
        return (self.romfs / THEME).read_bytes()

    def refuses(self, ids, text):
        """Play's checks and the sync itself refuse with `text`, and nothing in the game changes."""
        before = self.snapshot()
        self.assertEqual(launcher.files_block(set(ids), self.all_mods(), self.settings), text)
        with self.assertRaises(layer.LayerError) as ctx:
            self.run_sync(*ids)
        self.assertEqual(str(ctx.exception), text)
        self.assertEqual(self.snapshot(), before)
        self.assertFalse(self.backups().exists())

    def app(self):
        web = Path(self._tmp.name) / "web"
        web.mkdir(exist_ok=True)
        return server.App(self.settings, self.settings.state / "settings.json", web=web)

    # tests ---------------------------------------------------------------------------------------------------------
    def test_move_mod_builds_layout_and_restores_on_off(self):
        self.layout_mod("a", {"scorebug.json": [{"file": THEME, "asset": "Scorebar", "x": 40, "y": 838}]})
        parts = layer.layout_parts(self.mod("a"))
        self.assertEqual([(rel, p.kind) for rel, p in parts], [(THEME, "layout")])
        self.run_sync("a")
        self.assertEqual(frame_xy(self.layout_now()), (40.0, 838.0))
        self.assertEqual(len(self.layout_now()), len(self.original))
        self.assertEqual((self.backups() / "romfs" / THEME).read_bytes(), self.original)
        self.assertEqual(layer.mod_state(self.settings, self.mod("a"), self.wanted("a")), "on")
        self.assertFalse(layer.needs_sync(self.settings, self.wanted("a")))
        self.run_sync()
        self.assertEqual(self.layout_now(), self.original)
        self.assertFalse(self.backups().exists())

    def test_style_mod_applies_and_mod_state_on(self):
        self.layout_mod("s", {"style.json": [self.style([[self.frame_off, "11223344"]])]})
        lang = self.romfs / "NSW/UI/GAME/THEME1.LANG_EN"
        lang.write_bytes(b"words")
        self.run_sync("s")
        game = self.layout_now()
        self.assertEqual(game[self.frame_off:self.frame_off + 4], bytes.fromhex("11223344"))
        self.assertEqual(game[self.frame_off + 4:], self.original[self.frame_off + 4:])
        self.assertEqual(layer.mod_state(self.settings, self.mod("s"), self.wanted("s")), "on")
        self.assertEqual(lang.read_bytes(), b"words")   # a style writes no words

    def test_wrong_of_refuses_play_changes_nothing(self):
        self.layout_mod("s", {"style.json": [self.style([[16, "00"]], of="0" * 40)]}, name="Glass Bar")
        self.refuses({"s"}, f"Glass Bar's scorebug style was made for another version of the game's {THEME}, so "
                            "nothing was changed. Switch Glass Bar off to play.")

    def test_unknown_asset_refuses_play_changes_nothing(self):
        self.layout_mod("m", {"m.json": [{"file": THEME, "asset": "Nowhere", "x": 1}]}, name="Mover")
        self.refuses({"m"}, f"Mover moves Nowhere, which the game's {THEME} does not have, so nothing was changed. "
                            "Switch Mover off to play.")

    def test_stale_recipe_shows_on_its_row_before_play(self):
        self.layout_mod("s", {"style.json": [self.style([[16, "00"]], of="0" * 40)]}, name="Glass Bar")
        self.layout_mod("m", {"m.json": [{"file": THEME, "asset": "Nowhere", "x": 1}]}, name="Mover")
        self.layout_mod("ok", {"m.json": [{"file": THEME, "asset": "Scorebar", "x": 1}]}, name="Fine")
        for mod_id, text, name in (("s", "Glass Bar's scorebug style was made for another version", "Glass Bar"),
                                   ("m", "Mover moves Nowhere", "Mover")):
            with self.assertRaises(applier.PackNote) as caught:
                applier.layer_status(self.mod(mod_id), self.settings, {mod_id}, self.all_mods())
            self.assertEqual(caught.exception.kind, "stale")
            self.assertTrue(str(caught.exception).startswith(text), str(caught.exception))
            self.assertTrue(str(caught.exception).endswith(f"Switch {name} off to play."))
            # switched off it is no error: nothing of it is in the game
            self.assertFalse(applier.layer_status(self.mod(mod_id), self.settings, set(), self.all_mods()))
        self.assertFalse(applier.layer_status(self.mod("ok"), self.settings, {"ok"}, self.all_mods()))
        app = self.app()
        with mock.patch("app.builder.state", return_value={}):
            app.select({"id": "s", "on": True})
            rows = {m["id"]: m for m in app.state(refresh=True)["mods"]}
        self.assertTrue(rows["s"]["status_error"].startswith("Glass Bar's scorebug style was made"))
        self.assertIsNone(rows["s"]["status_note"])
        self.assertIsNone(rows["ok"]["status_error"])

    def test_changed_game_file_wins_over_stale_recipe(self):
        path = self.layout_mod("m", {"m.json": [{"file": THEME, "asset": "Scorebar", "x": 40}]}, name="Mover")
        self.run_sync("m")
        (path / "layouts" / "m.json").write_text(json.dumps([{"file": THEME, "asset": "Nowhere", "x": 1}]))
        layer.packs.forget_hashes()
        with self.assertRaises(applier.PackNote) as caught:
            applier.layer_status(self.mod("m"), self.settings, {"m"}, self.all_mods())
        self.assertEqual(caught.exception.kind, "stale")
        (self.romfs / THEME).write_bytes(self.original + b"someone else")
        layer.packs.forget_hashes()
        with self.assertRaises(applier.PackRefused) as caught:
            applier.layer_status(self.mod("m"), self.settings, {"m"}, self.all_mods())
        self.assertNotIsInstance(caught.exception, applier.PackNote)
        self.assertEqual(str(caught.exception), layer._foreign_text(THEME))

    def test_out_of_range_recipe_blocked_at_switch_on(self):
        self.layout_mod("far", {"s.json": [{"file": THEME, "asset": "Scorebar", "x": 1e39}]}, name="Far")
        self.layout_mod("big", {"s.json": [{"file": THEME, "asset": "Scorebar", "scale": 1e307}]}, name="Big")
        for mod_id, name, why in (("far", "Far", recipe.UNSUPPORTED), ("big", "Big", recipe.BAD_SCALE)):
            self.assertEqual(mods.blocked_reason(self.mod(mod_id)), why)
            self.assertEqual(launcher.files_block({mod_id}, self.all_mods(), self.settings), f"{name}: {why}")

    def test_hostile_whole_file_refuses_in_one_sentence(self):
        bad = bytearray(self.original)
        bad[0x10:0x14] = (99).to_bytes(4, "little")   # a directory that can't be
        self.pack("w", {THEME: bytes(bad)}, {"name": "Whole"})
        self.layout_mod("m", {"m.json": [{"file": THEME, "asset": "Scorebar", "x": 40}]}, name="Mover")
        self.refuses({"w", "m"}, f"{THEME} is not a screen layout the manager can read, so nothing was changed.")
        with mock.patch.object(assh.Layout, "frame", side_effect=assh.struct.error("unpack_from requires more")):
            self.refuses({"m"}, f"Mover's move of Scorebar doesn't fit the game's {THEME}, so nothing was changed. "
                                "Switch Mover off to play.")

    def test_check_layout_plan_uses_the_index_spellings(self):
        self.layout_mod("m", {"m.json": [{"file": THEME, "asset": "Scorebar", "x": 40}]})
        real = layer.targets
        with mock.patch.object(layer, "targets", side_effect=real) as targets:
            layer.check_layout_plan(self.settings, self.wanted("m"))
        self.assertEqual(targets.call_args.args[1], layer._index_spellings(self.settings))
        self.assertTrue(targets.call_args.args[1])

    def test_unlistable_layouts_folder_blocks(self):
        self.layout_mod("m", {"m.json": [{"file": THEME, "asset": "Scorebar", "x": 40}]})
        with mock.patch.object(recipe, "files", side_effect=PermissionError("denied")):
            self.assertEqual(mods.blocked_reason(self.mod("m")), "The manager can't open this mod's layouts folder; "
                                                                 "check that it is still there and not locked.")

    def test_style_after_whole_file_starts_from_original_and_wins(self):
        moved = recipe.Build(self.original, self.original, THEME)
        moved.apply({"file": THEME, "asset": "Scorebar", "x": 100, "y": 100}, "w")
        self.pack("w", {THEME: moved.bytes()}, {"name": "Whole"})
        self.layout_mod("s", {"style.json": [self.style([[self.frame_off, "11223344"]])]}, name="Style")
        plan = layer.targets(self.wanted("w", "s"))
        self.assertEqual(layer.wins(plan), {"s": {"w": 1}})
        self.run_sync("w", "s")
        game = self.layout_now()
        self.assertEqual(frame_xy(game), (1390.0, 838.0))   # the style starts from the game's own layout
        self.assertEqual(game[self.frame_off:self.frame_off + 4], bytes.fromhex("11223344"))
        files = self.app().mod_changes({"id": ["s"]})["files"]
        self.assertEqual(files[0]["wins_over"], ["Whole"])
        files = self.app().mod_changes({"id": ["w"]})["files"]
        self.assertEqual((files[0]["path"], files[0]["loses_to"]), (THEME, ["Style"]))

    def test_move_on_top_of_whole_file(self):
        moved = recipe.Build(self.original, self.original, THEME)
        moved.apply({"file": THEME, "asset": "Scorebar", "x": 100, "y": 100}, "w")
        self.pack("w", {THEME: moved.bytes()}, {"name": "Whole"})
        self.layout_mod("m", {"m.json": [{"file": THEME, "asset": "Scorebar", "y": 900}]})
        self.assertEqual(layer.wins(layer.targets(self.wanted("w", "m"))), {})
        self.run_sync("w", "m")
        self.assertEqual(frame_xy(self.layout_now()), (100.0, 900.0))
        # the whole file after the recipes in the list still comes first: recipes go on top of whole files
        self.assertEqual(layer.wins(layer.targets(self.wanted("m", "w"))), {})
        self.run_sync("m", "w")
        self.assertEqual(frame_xy(self.layout_now()), (100.0, 900.0))

    def test_two_mods_library_order_then_file_order(self):
        self.layout_mod("a", {"b.json": [{"file": THEME, "asset": "Scorebar", "x": 10}],
                              "a.json": [{"file": THEME, "asset": "Scorebar", "x": 20, "y": 5}]})
        self.layout_mod("b", {"x.json": [{"file": THEME, "asset": "Scorebar", "x": 30}]})
        self.run_sync("a")
        self.assertEqual(frame_xy(self.layout_now()), (10.0, 5.0))
        self.run_sync("a", "b")
        self.assertEqual(frame_xy(self.layout_now()), (30.0, 5.0))
        self.assertEqual(layer.wins(layer.targets(self.wanted("a", "b"))), {"b": {"a": 1}})
        self.run_sync("b", "a")
        self.assertEqual(frame_xy(self.layout_now()), (10.0, 5.0))
        self.run_sync()
        self.assertEqual(self.layout_now(), self.original)

    def test_layouts_no_longer_blocked(self):
        self.assertIn("layouts", mods.SUPPORTED_LAYER_PARTS)
        self.layout_mod("a", {"s.json": [{"file": THEME, "asset": "Scorebar", "x": 40}]})
        self.layout_mod("b", {"s.json": [{"file": THEME, "asset": "Scorebar", "pieces": [{"texture": "esl"}]}]})
        self.pack("c", {"s.json": b"{not json"}, sub="layouts")
        self.assertIsNone(mods.blocked_reason(self.mod("a")))
        self.assertEqual(mods.blocked_reason(self.mod("b")),
                         "This mod's screen layouts restyle the scorebug in ways the manager can't do yet.")
        self.assertEqual(mods.blocked_reason(self.mod("c")),
                         "This mod has a screen layout file the manager can't read: layouts/s.json.")

    def test_blocked_layout_mod_never_on(self):
        self.layout_mod("b", {"s.json": [{"file": THEME, "asset": "Scorebar", "colours": [{"from": "#000000"}]}]},
                        name="Midnight")
        self.assertEqual(applier.layer_mods({"b"}, self.all_mods(), self.settings), [])
        self.assertEqual(launcher.files_block({"b"}, self.all_mods(), self.settings),
                         "Midnight: This mod's screen layouts restyle the scorebug in ways the manager can't do yet.")
        with self.assertRaises(layer.LayerError):
            layer.layout_parts(self.mod("b"))

    def test_changes_lists_style_and_moves(self):
        self.layout_mod("a", {"s.json": [dict(self.style([[self.frame_off, "11223344"]]), asset="Scorebar", x=40,
                                              y=838.5),
                                         {"file": THEME, "asset": "BottomTicker", "scale": 1.25}]}, name="A")
        self.layout_mod("b", {"s.json": [{"file": THEME, "asset": "Scorebar", "x": 3}]}, name="B")
        files = self.app().mod_changes({"id": ["a"]})["files"]
        self.assertEqual(files, [{"path": THEME, "kind": "layout", "merged": True, "wins_over": [],
                                  "loses_to": ["B"],
                                  "changes": [{"name": "style", "note": "starts from the game's own layout"},
                                              {"name": "moved Scorebar", "note": "to 40, 838.5"},
                                              {"name": "scaled BottomTicker", "note": "to 1.25 times its size"}]}])
        files = self.app().mod_changes({"id": ["b"]})["files"]
        self.assertEqual((files[0]["wins_over"], files[0]["loses_to"]), (["A"], []))
        target = layer.targets(self.wanted("a"))[THEME]
        (self.romfs / THEME).write_bytes(self.original + bytes(16))   # another game version
        self.assertEqual(layer.layout_changes(self.settings, target, "a")[0],
                         {"name": "style", "note": "made for another version of the game"})

    def test_input_hash_changes_with_recipe(self):
        path = self.layout_mod("a", {"s.json": [{"file": THEME, "asset": "Scorebar", "x": 40}]})
        before = layer.input_hash(layer.targets(self.wanted("a"))[THEME])
        self.run_sync("a")
        (path / "layouts" / "s.json").write_text(json.dumps([{"file": THEME, "asset": "Scorebar", "x": 41}]))
        layer.packs.forget_hashes()
        after = layer.input_hash(layer.targets(self.wanted("a"))[THEME])
        self.assertNotEqual(before, after)
        self.assertTrue(layer.needs_sync(self.settings, self.wanted("a")))
        self.assertEqual(layer.mod_state(self.settings, self.mod("a"), self.wanted("a")), "older")
        self.run_sync("a")
        self.assertEqual(frame_xy(self.layout_now()), (41.0, 838.0))

    def test_missing_layout_file_refuses(self):
        self.layout_mod("a", {"s.json": [{"file": "NSW/UI/GAME/THEME9.NSW", "asset": "Scorebar", "x": 40}]},
                        name="Nine")
        self.assertEqual(layer.missing_files(self.settings, self.mod("a")), ["NSW/UI/GAME/THEME9.NSW"])
        self.assertEqual(launcher.files_block({"a"}, self.all_mods(), self.settings),
                         applier.missing_text(self.mod("a"), "NSW/UI/GAME/THEME9.NSW"))

    def test_layer_builds_pieces_recipe(self):
        """Phase 7a: pieces, colours and text recipes are carried out at Play and come out when switched off."""
        texture = "tex_2"    # the fixture's first image under the scorebug frame
        self.layout_mod("p", {"pieces.json": [{"file": THEME, "asset": "Scorebar",
                                               "pieces": [{"texture": texture, "color": "#ff0000", "opacity": 50,
                                                           "dx": 4}],
                                               "colours": [{"from": "#ffffff", "kind": "image", "to": "#00ff00"}]}]})
        self.assertIsNone(mods.blocked_reason(self.mod("p")))
        self.run_sync("p")
        lay = assh.Layout(self.layout_now())
        a = lay.find("Scorebar")
        imgs = [n for n in lay.nodes(a) if n.kind == 0x18]
        self.assertEqual(tuple(lay.data[imgs[0].off:imgs[0].off + 4]), (0xFF, 0, 0, 128))
        self.assertEqual(imgs[0].x, 14.0)
        self.assertEqual(tuple(lay.data[imgs[1].off:imgs[1].off + 3]), (0, 0xFF, 0))
        self.assertEqual(layer.mod_state(self.settings, self.mod("p"), self.wanted("p")), "on")
        self.run_sync()
        self.assertEqual(self.layout_now(), self.original)

    def test_restyle_matching_nothing_is_logged_and_shown(self):
        """A pieces list that matches nothing skips the rest of its entry; Play's log and SHOW CHANGES say so."""
        self.layout_mod("p", {"p.json": [{"file": THEME, "asset": "Scorebar",
                                          "pieces": [{"texture": "nothing_here", "opacity": 0}],
                                          "colours": [{"from": "#ffffff", "to": "#000000"}]}]}, name="Pieces")
        lines = []
        layer.sync(self.settings, self.wanted("p"), lines.append)
        self.assertTrue(any("Pieces: its piece rules for Scorebar match nothing" in x for x in lines), lines)
        self.assertEqual(self.layout_now(), self.original)     # the colours of that entry were skipped too
        target = layer.targets(self.wanted("p"))[THEME]
        notes = layer.layout_changes(self.settings, target, "p")
        self.assertIn("matches nothing", notes[0]["note"])
