import tempfile
import unittest
from pathlib import Path

from app import mods, patchsets

SPEED = """# Real Pitch Speed: exit velocity
set  pitch_ev  MLB_PITCH_EV  1   # the switch

site pitch_ev  main  1681f20  52a852c8  52a84908   # low speed 50
site pitch_ev  main  1681f24  52a85909  52a85bc9
"""


def _mod(root: Path, mod_id: str, text: str | None, order: int = 100) -> mods.Mod:
    folder = root / mod_id
    folder.mkdir(parents=True, exist_ok=True)
    path = None
    if text is not None:
        path = folder / "patches.txt"
        path.write_text(text, encoding="utf-8")
    return mods.Mod(id=mod_id, name=mod_id.title(), description="", folder=folder, art="",
                    files=None, runtime=None, server=None, profile=None, order=order,
                    patches=path)


class NotesTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)

    def test_data_and_page_lines_counted(self):
        sets = {s.name: s for s in patchsets.parse("set a MLB_A 1\ndata a main 20 fnv64:0011223344556677 01\n"
                                                   "set b MLB_B 1\npage b 40 deadbeef\nset c MLB_C 1\n")}
        self.assertEqual((sets["a"].data, sets["b"].data, sets["c"].data), (1, 1, 0))

    def test_first_sentence(self):
        self.assertEqual(patchsets.first_sentence("One: two, three. Four."), "One: two, three.")
        self.assertEqual(patchsets.first_sentence("No full stop"), "No full stop")
        self.assertEqual(patchsets.first_sentence(""), "")

    def test_combine_adds_the_mod_sentence_for_sets_without_one(self):
        a = _mod(self.root, "aaa", "#: own: Mine.\nset own MLB_OWN 1\nset plain MLB_PLAIN 1\n")
        a.description = "Fixes things. More words."
        text, spans = patchsets.combine([a])
        self.assertEqual(text, f"# --- aaa: {a.patches}\n#: own: Mine.\nset own MLB_OWN 1\nset plain MLB_PLAIN 1\n"
                               "#: plain: Part of Aaa.\n")   # after the file's own lines: their line numbers hold
        self.assertEqual(spans, [("aaa", a.patches, 1, 5)])
        self.assertEqual({s.name: s.description for s in patchsets.parse(text)},
                         {"own": "Mine.", "plain": "Part of Aaa."})

    def test_mod_note_is_short_not_the_mod_description(self):
        a = _mod(self.root, "aaa", "set plain MLB_PLAIN 1\n")
        a.description = "A long first sentence that runs on and on over three lines of the in-game list. More."
        self.assertEqual(patchsets.mod_note(a), "Part of Aaa.")   # 13 sets of one mod must not repeat a paragraph
        a.name = ""
        self.assertEqual(patchsets.mod_note(a), "")


class ReadSetsTests(unittest.TestCase):
    def test_set_lines_with_comments_and_blanks(self):
        text = "# head\n\n   \nset a MLB_A 1 # on by default\n  set b MLB_B 0\n#set c MLB_C 1\n"
        self.assertEqual(patchsets.read_sets(text), [("a", "MLB_A", 1), ("b", "MLB_B", 0)])

    def test_other_kinds_are_ignored(self):
        text = ("set a MLB_A 1\n"
                "site a main 10 d503201f d503201f\n"
                "spin main 100 104\n"
                "data a main 200 0102\n"
                "page a 40 deadbeef\n"
                "frobnicate whatever 1 2 3\n"
                "set b MLB_B 0\n")
        self.assertEqual(patchsets.read_sets(text), [("a", "MLB_A", 1), ("b", "MLB_B", 0)])

    def test_malformed_set_line_is_left_to_the_generator(self):
        self.assertEqual(patchsets.read_sets("set a MLB_A\nset b MLB_B x\n"),
                         [("b", "MLB_B", "x")])


class CollectTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)

    def test_lists_every_set_in_mod_order(self):
        all_mods = [_mod(self.root, "speed", SPEED), _mod(self.root, "plain", None),
                    _mod(self.root, "other", "set x MLB_X 0\nset y MLB_Y 1\n")]
        self.assertEqual(patchsets.collect(all_mods), [
            {"mod": "speed", "name": "pitch_ev", "env": "MLB_PITCH_EV", "default": 1},
            {"mod": "other", "name": "x", "env": "MLB_X", "default": 0},
            {"mod": "other", "name": "y", "env": "MLB_Y", "default": 1}])

    def test_same_set_name_in_two_mods_names_both(self):
        all_mods = [_mod(self.root, "first", "set shared MLB_A 1\n"),
                    _mod(self.root, "second", "set shared MLB_B 1\n")]
        with self.assertRaises(patchsets.PatchSetError) as cm:
            patchsets.collect(all_mods)
        self.assertIn("first", str(cm.exception))
        self.assertIn("second", str(cm.exception))
        self.assertIn("shared", str(cm.exception))

    def test_same_switch_in_two_mods_names_both(self):
        all_mods = [_mod(self.root, "first", "set a MLB_SAME 1\n"),
                    _mod(self.root, "second", "set b MLB_SAME 1\n")]
        with self.assertRaises(patchsets.PatchSetError) as cm:
            patchsets.collect(all_mods)
        self.assertIn("first", str(cm.exception))
        self.assertIn("second", str(cm.exception))
        self.assertIn("MLB_SAME", str(cm.exception))

    def test_unreadable_file_names_the_mod(self):
        mod = _mod(self.root, "gone", "set a MLB_A 1\n")
        mod.patches.unlink()
        for call in (lambda: patchsets.collect([mod]), lambda: patchsets.combine([mod])):
            with self.subTest(call=call):
                with self.assertRaises(patchsets.PatchSetError) as cm:
                    call()
                self.assertIn("gone", str(cm.exception))

    def test_unchecked_collect_lists_duplicates_without_raising(self):
        all_mods = [_mod(self.root, "first", "set a MLB_A 1\n"),
                    _mod(self.root, "second", "set a MLB_A 1\n")]
        self.assertEqual(len(patchsets.collect(all_mods, check=False)), 2)


class CombineTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)

    def test_content_and_order(self):
        a = _mod(self.root, "aaa", "set a MLB_A 1\nsite a main 10 1 2")  # no final newline
        b = _mod(self.root, "bbb", None)
        c = _mod(self.root, "ccc", "set c MLB_C 0\n")
        text, spans = patchsets.combine([a, b, c])
        self.assertEqual(text, f"# --- aaa: {a.patches}\nset a MLB_A 1\nsite a main 10 1 2\n#: a: Part of Aaa.\n"
                               f"# --- ccc: {c.patches}\nset c MLB_C 0\n#: c: Part of Ccc.\n")
        self.assertEqual(spans, [("aaa", a.patches, 1, 4), ("ccc", c.patches, 5, 7)])

    def test_nothing_without_patch_mods(self):
        self.assertEqual(patchsets.combine([_mod(self.root, "plain", None)]), ("", []))


MTSM_STYLE = """# Hitting mods
#group Hitting
#: big_fly: Balls come off the bat harder.
#tag big_fly: Experimental
#dial big_fly 1.5 0.5 4 0.25 Power x
set  big_fly MLB_MOD_BIGFLY 0
site big_fly main 100 11111111 11111111 $big_fly:s1 22222222 33333333
#group Pitching
#: watch: Watches a spot.
set watch MLB_MOD_WATCH 0
site watch main 200 44444444 44444444
set hand MLB_MOD_HAND 0
#turns hand power
site hand main 300 55555555 aa0303f0 55555555
set page MLB_MOD_PAGE 0
site page sdk 400 66666666 @page:x9 66666666
"""


def _code_mod(root: Path, mod_id: str, files: dict, patches: str | None = None) -> mods.Mod:
    mod = _mod(root, mod_id, patches)
    code = mod.folder / "code"
    code.mkdir()
    for name, text in files.items():
        (code / name).write_text(text, encoding="utf-8")
    mod.code = code
    return mod


class CodeFolderTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)

    def test_code_folder_files_in_name_order(self):
        mod = _code_mod(self.root, "mixed", {"b.patch": "set b MLB_B 0\n", "a.patch": "set a MLB_A 0\n",
                                             "notes.txt": "set n MLB_N 0\n"}, patches="set p MLB_P 1\n")
        (mod.code / "dir.patch").mkdir()
        self.assertEqual([p.name for p in patchsets.files_of(mod)], ["patches.txt", "a.patch", "b.patch"])
        self.assertEqual([s["name"] for s in patchsets.collect([mod])], ["p", "a", "b"])

    def test_parse_directives(self):
        sets = {s.name: s for s in patchsets.parse(MTSM_STYLE)}
        self.assertEqual(list(sets), ["big_fly", "watch", "hand", "page"])
        fly = sets["big_fly"]
        self.assertEqual((fly.env, fly.default, fly.group), ("MLB_MOD_BIGFLY", 0, "Hitting"))
        self.assertEqual(fly.description, "Balls come off the bat harder.")
        self.assertEqual(fly.tags, ["Experimental"])
        self.assertEqual(fly.dials, [{"name": "big_fly", "start": "1.5", "low": "0.5", "high": "4",
                                      "step": "0.25", "label": "Power x"}])
        self.assertEqual(fly.sites, [("main", 0x100, 0x11111111,
                                      ["11111111", "$big_fly:s1", "22222222", "33333333"])])
        self.assertEqual((sets["watch"].group, sets["watch"].description), ("Pitching", "Watches a spot."))
        self.assertEqual(sets["hand"].dials, [{"name": "power", "turns": True}])
        self.assertEqual(sets["watch"].mtsm_words, [])

    def test_parse_marks_mtsm_words(self):
        sets = {s.name: s for s in patchsets.parse(MTSM_STYLE)}
        self.assertEqual(sets["big_fly"].mtsm_words, [])   # a declared dial word: our generator reads it (2b)
        self.assertEqual(sets["hand"].mtsm_words, ["aa0303f0"])
        self.assertEqual(sets["page"].mtsm_words, ["@page:x9"])

    def test_declared_dial_words_are_ours(self):
        sets = {s.name: s for s in patchsets.parse("#dial d 1 0 2 0.5 D\nset a A 0\nsite a main 0 1 $d:s0 $d:s31 1\n")}
        self.assertEqual(sets["a"].mtsm_words, [])

    def test_undeclared_dial_word_is_mtsm(self):
        text = ("#dial d 1 0 2 0.5 D\nset a A 0\nsite a main 0 1 $e:s1 1\n"
                "set b B 0\nsite b main 4 1 $d:d1 1\nset c C 0\nsite c main 8 1 $d:s32 1\n")
        sets = {s.name: s for s in patchsets.parse(text)}
        self.assertEqual([sets[n].mtsm_words for n in "abc"], [["$e:s1"], ["$d:d1"], ["$d:s32"]])

    def test_set_gets_dials_it_loads(self):
        text = "#dial power 2 1 4 0.5 Power x\nset fly F 0\nsite fly main 0 1 $power:s2 1\nsite fly main 4 1 $power:s3 1\n"
        fly = patchsets.parse(text)[0]
        self.assertEqual(fly.dials, [{"name": "power", "start": "2", "low": "1", "high": "4", "step": "0.5",
                                      "label": "Power x", "loads": True}])

    def test_bad_dial_lines(self):
        good = "#dial a 1 0 2 0.5 Label words\n#dial _b -1 -2 3 1\n"
        self.assertEqual(patchsets.bad_dial_lines(good), [])
        for line in ("#dial a 1 0 2", "#dial 9a 1 0 2 1", "#dial a x 0 2 1", "#dial a 3 0 2 1", "#dial a 1 0 2 0",
                     "#dial a 1 0 2 -1", "#dial a nan 0 2 1", "#dial a-b 1 0 2 1"):
            with self.subTest(line=line):
                self.assertEqual(patchsets.bad_dial_lines(line + "\n"), [line])
        self.assertEqual(patchsets.bad_dial_lines("#dial a 1 0 2 1\n#dial a 1 0 2 1\n"), ["#dial a 1 0 2 1"])

    def test_two_own_files_declaring_one_dial_stop(self):
        a = _mod(self.root, "aaa", "#dial power 1 0 2 1\nset a MLB_A 0\n")
        b = _mod(self.root, "bbb", "#dial power 1 0 2 1\nset b MLB_B 0\n")
        with self.assertRaisesRegex(patchsets.PatchSetError, "'aaa' and 'bbb' both declare the code mod dial 'power'"):
            patchsets.collect([a, b])
        patchsets.collect([a, b], check=False)

    def test_dial_numbers_ascii_only(self):
        for line in ("#dial a 1 0 2 1_0", "#dial a \u0661 0 2 1", "#dial a 1 0 2 0x1", "#dial a 1e999 0 2 1"):
            with self.subTest(line=line):
                self.assertEqual(patchsets.bad_dial_lines(line + "\n"), [line])

    def test_keep_drops_unneeded_dial_lines(self):
        text = ("#dial a 1 0 2 1\n#dial b 1 0 2 1\n#dial c 1 0 2 1\n#dial unused 1 0 2 1\n"
                "set a A 0\nset x X 0\n#turns x b\nset y Y 0\nsite y main 0 1 $c:s1 1\nset z Z 0\n")
        dials = lambda kept: [l.split()[1] for l in patchsets._keep(text, kept).splitlines() if l.startswith("#dial")]
        self.assertEqual(dials({"a", "x", "y"}), ["a", "b", "c"])
        self.assertEqual(dials({"z"}), [])
        self.assertEqual(dials({"y"}), ["c"])

    def test_global_marks_named_set_or_whole_file(self):
        one = {s.name: s for s in patchsets.parse("#global b\nset a A 0\nset b B 0\n")}
        self.assertEqual((one["a"].mtsm_words, one["b"].mtsm_words), ([], ["#global"]))
        every = patchsets.parse("#global\nset a A 0\nset b B 0\n")
        self.assertEqual([s.mtsm_words for s in every], [["#global"], ["#global"]])

    def test_combine_unchanged_without_leave_out(self):
        a = _mod(self.root, "aaa", SPEED)
        self.assertEqual(patchsets.combine([a], drop={}, only={}), patchsets.combine([a]))
        self.assertEqual(patchsets.combine([a])[0], f"# --- aaa: {a.patches}\n" + SPEED + "#: pitch_ev: Part of Aaa.\n")

    def test_combine_leaves_out_sets(self):
        mod = _code_mod(self.root, "mtsm", {"x.patch": MTSM_STYLE})
        text, spans = patchsets.combine([mod], drop={patchsets.path_key(mod.code / "x.patch"): {"big_fly", "hand", "page"}})
        lines = [l for l in text.splitlines() if l.strip() and not l.startswith("#")]
        self.assertEqual([l.split()[:2] for l in lines], [["set", "watch"], ["site", "watch"]])
        self.assertEqual(spans, [("mtsm", mod.code / "x.patch", 1, text.count("\n"))])

    def test_sets_only_drops_spin(self):
        mod = _mod(self.root, "theirs", "set a MLB_A 0\nsite a main 10 1 1\nspin main 100 104\n")
        text, _ = patchsets.combine([mod], only={patchsets.path_key(mod.patches): {"a"}})
        self.assertNotIn("spin", text)
        self.assertIn("site a main 10 1 1", text)
        self.assertEqual(patchsets.combine([mod], only={patchsets.path_key(mod.patches): set()}), ("", []))

    def test_blame_finds_the_set_of_a_failing_line(self):
        mod = _mod(self.root, "theirs", "set a MLB_A 0\nsite a main 10 1 2\n")
        text, spans = patchsets.combine([mod])
        err = f"Traceback ...\nrecomp.patches.PatchError: C:/x/patches.txt:3: cannot parse 'site a main 10 1 2'\n"
        self.assertEqual(patchsets.blame(err, text, spans, None), [(mod.patches, "a", None, None)])
        err = "patches.PatchError: main+0x10: the alternatives write different flags"
        self.assertEqual(patchsets.blame(err, text, spans, None), [(None, None, "main", 0x10)])
        err = "patches.PatchError: 0x7000000010: patched instruction is a ret"
        layout = [{"name": "main", "base": "0x7000000000", "size": "0x100"}]
        self.assertEqual(patchsets.blame(err, text, spans, layout), [(None, None, "main", 0x10)])


class LocateTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        self.other = _mod(self.root, "other", "set x MLB_X 0\nsite x main 100 1 2\n")
        self.speed = _mod(self.root, "speed", SPEED)
        self.all = [self.other, self.speed]
        self.text, self.spans = patchsets.combine(self.all)
        self.layout = [{"name": "main", "base": "0x7000000000", "size": "0x4b34000"},
                       {"name": "sdk", "base": "0x7004c00000", "size": "0xc5e000"}]

    def test_module_offset_in_error(self):
        err = "patches.PatchError: main+0x1681f24: module has 00000000, the patch expects 52a85909"
        hint = patchsets.locate(err, self.all, self.spans, self.layout)
        self.assertIn("speed", hint)
        self.assertIn(str(self.speed.patches), hint)
        self.assertNotIn("other", hint)

    def test_absolute_address_in_error(self):
        err = "patches.PatchError: 0x7001681f20: patched instruction is a br"
        self.assertIn("speed", patchsets.locate(err, self.all, self.spans, self.layout))

    def test_combined_file_line_in_error(self):
        err = f"patches.PatchError: C:\\x\\patches.txt:{self.spans[1][2] + 1}: set pitch_ev defined twice"
        self.assertIn("speed", patchsets.locate(err, self.all, self.spans, self.layout))

    def test_nothing_found(self):
        self.assertIsNone(patchsets.locate("MemoryError", self.all, self.spans, self.layout))
        self.assertIsNone(patchsets.locate("sdk+0x10: bad", self.all, self.spans, None))


if __name__ == "__main__":
    unittest.main()
