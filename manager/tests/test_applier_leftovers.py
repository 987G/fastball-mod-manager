"""Script mods whose files are only partly in the game, and script mods that change a file a game-file mod is in."""
import dataclasses
import json
from pathlib import Path
from unittest import mock

from app import applier, launcher, library, mods, packs, releases, server
from tests.fixtures import GAME_FILES, PackFixture

# A mod of two files: each run line of its status says "installed", "older" or "original" for the pair.
SCRIPT = """import sys, pathlib
what, game, store = sys.argv[1], pathlib.Path(sys.argv[2]), pathlib.Path(sys.argv[3])
f = game / "game" / "romfs" / %r
if what == "install":
    store.mkdir(exist_ok=True)
    if not (store / "original").exists(): (store / "original").write_bytes(f.read_bytes())
    f.write_bytes(b"SCRIPT NEW")
elif what == "uninstall":
    if (store / "original").exists(): f.write_bytes((store / "original").read_bytes()); (store / "original").unlink()
else:
    now = f.read_bytes()
    print("menu:", {b"SCRIPT NEW": "installed", b"SCRIPT OLD": "older"}.get(now, "original"))
"""


class LeftoverCase(PackFixture):
    def setUp(self):
        super().setUp()
        self.rel = next(iter(GAME_FILES))
        self.file = self.romfs / self.rel

    def script_mod(self, present: bool = True, touches: bool = True) -> str:
        folder = self.settings.mods / "scripted"
        folder.mkdir()
        (folder / "run.py").write_text(SCRIPT % self.rel, encoding="utf-8")
        files = {"cwd": "{mod}", "installed_when": "menu: installed"}
        if present:
            files["present_when"] = "menu: (installed|older)"
        for what in ("install", "uninstall", "status"):
            files[what] = ["python", "run.py", what, "{game}", "{mod}/store"]
        doc = {"name": "Scripted", "description": "x", "files": files}
        if touches:
            doc["touches"] = [self.rel]
        (folder / "mod.json").write_text(json.dumps(doc), encoding="utf-8")
        return "scripted"

    def older_in_game(self) -> None:
        """What an update leaves until the next PLAY: the files of the version before."""
        store = self.settings.mods / "scripted" / "store"
        store.mkdir()
        (store / "original").write_bytes(self.file.read_bytes())
        self.file.write_bytes(b"SCRIPT OLD")

    def play(self, *selected) -> list:
        """PLAY's file steps for these mods; the steps it took."""
        packs.forget_hashes()
        all_mods = library.ordered(self.all_mods(), self.settings)
        self.assertIsNone(launcher.layer_block(set(selected), all_mods, self.settings))
        steps = applier.plan(set(selected), all_mods, self.settings)
        applier.apply(steps, all_mods, self.settings, lambda _line: None, selected=set(selected))
        packs.forget_hashes()
        return steps


class PartlyInstalled(LeftoverCase):
    def test_switched_off_while_an_older_version_is_in_the_game(self):
        self.script_mod()
        self.older_in_game()
        self.assertEqual(self.play(), [("uninstall", "scripted")])
        self.assertEqual(self.file.read_bytes(), GAME_FILES[self.rel])
        self.assertEqual(self.play(), [])

    def test_switched_on_it_is_installed_again(self):
        self.script_mod()
        self.older_in_game()
        self.assertEqual(self.play("scripted"), [("install", "scripted")])
        self.assertEqual(self.file.read_bytes(), b"SCRIPT NEW")
        self.assertEqual(self.play("scripted"), [])

    def test_without_present_when_all_is_as_before(self):
        self.script_mod(present=False)
        self.older_in_game()
        self.assertEqual(self.play(), [])
        self.file.write_bytes(b"SCRIPT NEW")
        self.assertEqual(self.play(), [("uninstall", "scripted")])

    def test_it_counts_as_in_the_game_for_an_update_and_a_removal(self):
        self.script_mod()
        self.older_in_game()
        [mod] = self.all_mods()
        self.assertFalse(applier.is_installed(mod, self.settings))
        self.assertTrue(applier.in_game(mod, self.settings, [mod]))
        self.assertTrue(server.App._files_in_game(mod, self.settings, "updated", [mod]))
        with mock.patch.object(releases, "installed", return_value={"scripted": "2026.12.1"}), \
                mock.patch.object(releases, "_is_on", return_value=False), \
                self.assertRaisesRegex(releases.ReleaseError, "still in the game"):
            releases.remove("scripted", self.settings, lambda _line: None)


class StuckFromBefore(LeftoverCase):
    """Up to 2026.12.20 a script mod that names no files was uninstalled over a pack's file: every PLAY refused from then
    on, but for one with the script mod on. That way out has to stay, and must lead back to a clean game."""

    def test_switching_the_script_mod_on_again_gets_out(self):
        self.script_mod(present=False, touches=False)
        self.pack("Packed", {self.rel: b"PACKED"})
        [pack] = [m.id for m in self.all_mods() if m.id != "scripted"]
        for way in (("scripted",), ("scripted", pack)):
            with self.subTest(way):
                self.play("scripted")
                self.play("scripted", pack)
                [script] = [m for m in self.all_mods() if m.id == "scripted"]
                applier._run(script, "uninstall", self.settings)   # what the old manager did
                with self.assertRaisesRegex(applier.StepFailed, "switch it on again"):
                    self.play()
                self.play(*way)
                self.assertEqual(self.file.read_bytes(), b"PACKED" if pack in way else b"SCRIPT NEW")
                self.play()
                self.play()
                self.assertEqual(self.file.read_bytes(), GAME_FILES[self.rel])


class SharedFile(LeftoverCase):
    def setUp(self):
        super().setUp()
        self.script_mod()
        self.pack("Packed", {self.rel: b"PACKED"})
        [self.packed] = [m.id for m in self.all_mods() if m.id != "scripted"]

    def test_from_the_pack_to_the_script_mod_in_one_play(self):
        self.play(self.packed)
        self.assertEqual(self.file.read_bytes(), b"PACKED")
        self.play("scripted")
        self.assertEqual(self.file.read_bytes(), b"SCRIPT NEW")
        self.assertEqual(self.play("scripted"), [])
        self.play()   # both off: the game's own file, not the pack's
        self.assertEqual(self.file.read_bytes(), GAME_FILES[self.rel])

    def test_and_back_to_the_pack(self):
        self.play("scripted")
        self.assertEqual(self.play(self.packed), [("uninstall", "scripted"), applier.SYNC])
        self.assertEqual(self.file.read_bytes(), b"PACKED")
        self.play()
        self.assertEqual(self.file.read_bytes(), GAME_FILES[self.rel])

    def both_from_before(self) -> None:
        """A game from the time when the script mod named no files: the pack went over the script's. Then an update
        brings the names, and makes the script's files in the game an older version's."""
        doc = self.settings.mods / "scripted" / "mod.json"
        new = doc.read_text(encoding="utf-8")
        old = json.loads(new)
        del old["touches"], old["files"]["present_when"]
        doc.write_text(json.dumps(old), encoding="utf-8")
        run = self.settings.mods / "scripted" / "run.py"
        script = run.read_text(encoding="utf-8")
        run.write_text(script.replace("SCRIPT NEW", "SCRIPT OLD").replace('b"SCRIPT OLD": "older"', 'b"-": "older"'), encoding="utf-8")
        self.play("scripted", self.packed)
        self.assertEqual(self.file.read_bytes(), b"PACKED")
        self.assertEqual((self.settings.mods / "scripted" / "store" / "original").read_bytes(), GAME_FILES[self.rel])
        doc.write_text(new, encoding="utf-8")
        # its status looks at more than the shared file, so it still sees the older version under the pack
        run.write_text(script.replace("now = f.read_bytes()", "now = f.read_bytes()\n    if now == b'PACKED' and "
                                      "(store / 'original').exists(): now = b'SCRIPT OLD'"), encoding="utf-8")

    def test_both_from_before_then_only_the_script_mod(self):
        self.both_from_before()
        self.play("scripted")
        self.assertEqual(self.file.read_bytes(), b"SCRIPT NEW")
        self.play()
        self.assertEqual(self.file.read_bytes(), GAME_FILES[self.rel])

    def test_both_from_before_then_only_the_pack(self):
        self.both_from_before()
        self.play(self.packed)
        self.assertEqual(self.file.read_bytes(), b"PACKED")
        self.assertEqual(self.play(self.packed), [])
        self.play()
        self.assertEqual(self.file.read_bytes(), GAME_FILES[self.rel])

    def test_both_from_before_then_both_off(self):
        self.both_from_before()
        self.play()
        self.assertEqual(self.file.read_bytes(), GAME_FILES[self.rel])
        self.assertEqual(self.play(), [])

    def test_both_from_before_then_the_script_mod_is_taken_out_alone(self):
        """What an update and REMOVE do: only the uninstall step, no selection. The next PLAY puts the pack back."""
        self.both_from_before()
        applier.apply([("uninstall", "scripted")], self.all_mods(), self.settings, lambda _line: None)
        self.assertEqual(self.file.read_bytes(), GAME_FILES[self.rel])
        self.play(self.packed)
        self.assertEqual(self.file.read_bytes(), b"PACKED")

    def test_a_pack_that_shares_no_file_stays_in_meanwhile(self):
        other = [r for r in GAME_FILES if r != self.rel][0]
        self.pack("Other", {other: b"OTHER"})
        [side] = [m.id for m in self.all_mods() if m.name == "Other"]
        self.play(self.packed, side)
        seen = []
        real = applier._run

        def look(mod, key, *args, **kwargs):
            if key == "install":
                seen.append((self.file.read_bytes(), (self.romfs / other).read_bytes()))
            return real(mod, key, *args, **kwargs)
        with mock.patch.object(applier, "_run", look):
            self.play("scripted", side)
        self.assertEqual(seen, [(GAME_FILES[self.rel], b"OTHER")])

    def test_both_on_is_refused_before_anything_changes(self):
        why = launcher.layer_block({"scripted", self.packed}, self.all_mods(), self.settings)
        self.assertIn("both change", why)

    def test_another_pack_goes_in_after_the_script(self):
        other = [r for r in GAME_FILES if r != self.rel][0]
        self.pack("Other", {other: b"OTHER"})
        steps = self.play("scripted", *[m.id for m in self.all_mods() if m.name == "Other"])
        self.assertEqual(steps, [("install", "scripted"), applier.SYNC])
        self.assertEqual((self.file.read_bytes(), (self.romfs / other).read_bytes()), (b"SCRIPT NEW", b"OTHER"))

    def test_a_play_cut_short_after_the_pack_came_out_is_finished_by_the_next(self):
        self.play(self.packed)
        real = applier._run

        def cut(mod, key, *args, **kwargs):
            if key == "install":
                raise applier.StepFailed(mod.id, "cut")
            return real(mod, key, *args, **kwargs)
        with mock.patch.object(applier, "_run", cut), self.assertRaises(applier.StepFailed):
            self.play("scripted")
        self.assertEqual(self.file.read_bytes(), GAME_FILES[self.rel])
        self.play("scripted")
        self.assertEqual(self.file.read_bytes(), b"SCRIPT NEW")


class UnnamedFiles(LeftoverCase):
    """A script mod that does not say which game files it changes (no "touches": every public Pitching++ up to 9.0). A pack
    may lie over one of them, and nobody can tell: every pack comes out before the script runs."""

    def setUp(self):
        super().setUp()
        self.script_mod(touches=False)
        run = self.settings.mods / "scripted" / "run.py"   # its status looks at more than the file the pack lies on
        run.write_text(run.read_text(encoding="utf-8").replace(
            "now = f.read_bytes()", "now = b'SCRIPT NEW' if (store / 'original').exists() else f.read_bytes()"), encoding="utf-8")
        self.other = [r for r in GAME_FILES if r != self.rel][0]
        self.pack("Packed", {self.rel: b"PACKED"})
        self.pack("Side", {self.other: b"SIDE"})
        self.play("scripted", "Packed", "Side")
        self.assertEqual(self.both(), (b"PACKED", b"SIDE"))   # nothing refuses that: it names no files

    def both(self) -> tuple:
        return self.file.read_bytes(), (self.romfs / self.other).read_bytes()

    def original(self) -> tuple:
        return GAME_FILES[self.rel], GAME_FILES[self.other]

    def fine(self) -> None:
        """PLAY goes on as it did before, with everything off too, and the game can be put back."""
        self.play("Packed", "Side")
        self.assertEqual(self.both(), (b"PACKED", b"SIDE"))
        self.assertEqual(self.play("Packed", "Side"), [])
        self.play()
        self.assertEqual(self.both(), self.original())

    def test_play_with_the_script_mod_switched_off(self):
        self.assertEqual(self.play("Packed", "Side"), [("uninstall", "scripted"), applier.SYNC])
        self.assertEqual(self.both(), (b"PACKED", b"SIDE"))
        self.fine()

    def test_play_with_everything_off(self):
        self.play()
        self.assertEqual(self.both(), self.original())
        self.fine()

    def test_play_with_the_script_mod_switched_on_again(self):
        self.play("Packed", "Side")
        steps = self.play("scripted", "Packed", "Side")
        self.assertEqual(steps, [("install", "scripted"), applier.SYNC])
        self.assertEqual((self.settings.mods / "scripted" / "store" / "original").read_bytes(), GAME_FILES[self.rel])
        self.fine()

    def test_an_update_takes_its_files_out(self):
        app = server.App(self.settings, self.settings.state / "settings.json")
        with mock.patch.object(releases, "installed", return_value={"scripted": "2026.12.1"}):
            app._take_out_before_update({"release": "2026.12.9"}, self.settings, lambda _line: None)
        self.assertEqual(self.both(), self.original())
        self.fine()

    def test_remove_takes_its_files_out(self):
        app = server.App(self.settings, self.settings.state / "settings.json")
        (self.settings.state / "selection.json").write_text('["Packed", "Side"]', encoding="utf-8")
        with mock.patch.object(releases, "installed", return_value={"scripted": "2026.12.1"}), \
                mock.patch.object(releases, "remove"):
            app._remove_mod(self.settings, "scripted")
        self.assertEqual(self.both(), self.original())
        self.fine()

    def test_a_script_that_names_its_files_leaves_the_other_packs_in(self):
        doc = self.settings.mods / "scripted" / "mod.json"
        doc.write_text(json.dumps(dict(json.loads(doc.read_text(encoding="utf-8")), touches=[self.rel])), encoding="utf-8")
        steps = [("uninstall", "scripted")]
        applier.apply(steps, self.all_mods(), self.settings, lambda _line: None)
        self.assertEqual(self.both(), (GAME_FILES[self.rel], b"SIDE"))
