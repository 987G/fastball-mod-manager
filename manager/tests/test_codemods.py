import dataclasses
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from app import codemods, config, mods, nso, patchsets
from tests.nso_fixtures import make_nso, words

# the made-up game's main: word i at offset 4*i
MAIN_WORDS = [0x11111111, 0x22222222, 0x33333333, 0x44444444, 0x55555555, 0x66666666]


class CodeModsFixture(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        root = Path(self._tmp.name)
        game = root / "game folder"
        exefs = game / "game" / "exefs"
        exefs.mkdir(parents=True)
        (exefs / "main").write_bytes(make_nso(words(*MAIN_WORDS)))
        (exefs / "sdk").write_bytes(make_nso(words(0xAAAAAAAA, 0xBBBBBBBB)))
        self.exefs = exefs
        self.settings = dataclasses.replace(config.Settings(), game=game, mods=root / "mods", state=root / "state")
        self.settings.mods.mkdir()
        nso.forget()
        dials = mock.patch("app.codemods.dials_supported", return_value=True)   # a runtime with mod/code-menu
        dials.start()
        self.addCleanup(dials.stop)

    def make_mod(self, mod_id: str, manifest: dict | None = None, patches: str | None = None,
                 code: dict | None = None) -> None:
        folder = self.settings.mods / mod_id
        folder.mkdir()
        data = dict({"name": mod_id.title()}, **(manifest or {}))
        if patches is not None:
            (folder / "patches.txt").write_text(patches, encoding="utf-8")
            data["patches"] = "patches.txt"
        if code is not None:
            (folder / "code").mkdir()
            for name, text in code.items():
                (folder / "code" / name).write_text(text, encoding="utf-8")
        (folder / "mod.json").write_text(json.dumps(data), encoding="utf-8")

    def plan(self) -> dict:
        return {cs.name: cs for cs in codemods.plan(self.settings, mods.load_all(self.settings))}


class PlanTests(CodeModsFixture):
    def test_fitting_sets_are_checked_and_kept(self):
        self.make_mod("ours", patches="set fits MLB_FITS 1\nsite fits main 4 22222222 22222222\n"
                                      "site fits sdk 0 aaaaaaaa d503201f\n")
        cs = self.plan()["fits"]
        self.assertEqual((cs.problem, cs.checked, cs.origin, cs.foreign), (None, True, "patches", None))
        self.assertEqual(codemods.row_text(cs), codemods.FITS)

    def test_mtsm_only_sets_left_out(self):
        self.make_mod("theirs", code={"a.patch": "#dial fly 1 0 2 0.5 Power\nset fly MLB_FLY 0\n"
                                                 "site fly main 0 11111111 $other:s1 11111111\n"
                                                 "set hand MLB_HAND 0\nsite hand main 4 22222222 aa0003f0 22222222\n"
                                                 "set ok MLB_OK 0\nsite ok main 8 33333333 33333333\n"})
        plan = self.plan()
        self.assertEqual((plan["fly"].problem, plan["hand"].problem, plan["ok"].problem), ("mtsm", "mtsm", None))
        self.assertEqual({(c.name, c.problem) for c in plan.values() if c.problem}, {("fly", "mtsm"), ("hand", "mtsm")})
        self.assertEqual(codemods.row_text(plan["fly"]),
                         "This code mod needs Mod the Show Manager's own code, so it can't run here.")

    def test_version_mismatch_left_out(self):
        self.make_mod("old", code={"a.patch": "set moved MLB_MOVED 0\nsite moved main 0 11111111 1\n"
                                              "site moved main 8 deadbeef 1\n"
                                              "set far MLB_FAR 0\nsite far main 400 11111111 1\n"
                                              "set elsewhere MLB_ELSE 0\nsite elsewhere rtld 0 11111111 1\n"})
        plan = self.plan()
        for name in ("moved", "far"):
            self.assertEqual(plan[name].problem, "version", name)
        self.assertEqual(plan["elsewhere"].problem, "module")
        self.assertEqual(codemods.row_text(plan["elsewhere"]),
                         "This code mod changes a part of the game the manager doesn't build, so it is left out.")
        self.assertEqual(codemods.row_text(plan["moved"]), "Made for another game version, so it is left out.")

    def test_unreadable_main_checks_nothing(self):
        (self.exefs / "main").unlink()
        self.make_mod("ours", patches="set a MLB_A 1\nsite a main 0 99999999 1\n")
        cs = self.plan()["a"]
        self.assertEqual((cs.problem, cs.checked), (None, False))
        self.assertIn("could not be read", codemods.row_text(cs))

    def test_taken_name_in_code_folder_left_out(self):
        self.make_mod("aaa", patches="set same MLB_SAME 1\n")
        self.make_mod("bbb", code={"x.patch": "set same MLB_OTHER 0\nset other MLB_SAME 0\nset fine MLB_FINE 0\n"})
        sets = codemods.plan(self.settings, mods.load_all(self.settings))
        self.assertEqual([(c.mod_id, c.name, c.problem) for c in sets],
                         [("aaa", "same", None), ("bbb", "same", "taken"), ("bbb", "other", "taken"),
                          ("bbb", "fine", None)])
        self.assertEqual(codemods.row_text(sets[1]), "Another mod already uses this code mod's name, so it is left out.")

    def test_imported_set_sorting_earlier_never_takes_a_release_name(self):
        self.make_mod("aaa-zip", patches="set foo MLB_FOO 0\nsite foo main 4 22222222 22222222\n")
        codemods.mark_imported(self.settings, "aaa-zip")
        self.make_mod("release", patches="set foo MLB_FOO2 1\nsite foo main 8 33333333 33333333\n")
        all_mods = mods.load_all(self.settings)
        sets = codemods.plan(self.settings, all_mods)
        self.assertEqual([(c.mod_id, c.problem) for c in sets], [("aaa-zip", "taken"), ("release", None)])
        drop, only = codemods.build_filter(self.settings, all_mods, sets, {"aaa-zip", "release"})
        self.assertEqual([s["mod"] for s in patchsets.collect(all_mods, drop=drop, only=only)], ["release"])

    def test_one_name_in_patches_and_code_keeps_the_patches_set(self):
        self.make_mod("ours", patches="set foo MLB_FOO 1\nsite foo main 4 22222222 22222222\n",
                      code={"a.patch": "set foo MLB_FOO 0\nsite foo main 8 33333333 33333333\n"})
        all_mods = mods.load_all(self.settings)
        sets = codemods.plan(self.settings, all_mods)
        self.assertEqual([(c.origin, c.problem) for c in sets], [("patches", None), ("code", "taken")])
        codemods.set_switch(self.settings, "ours", "foo", True)
        sets = codemods.plan(self.settings, all_mods)
        drop, only = codemods.build_filter(self.settings, all_mods, sets, {"ours"})
        text, _ = patchsets.combine(all_mods, drop=drop, only=only)
        self.assertIn("site foo main 4 22222222 22222222", text)
        self.assertNotIn("site foo main 8", text)
        self.assertEqual(codemods.env_values(self.settings, all_mods, {"ours"}, sets), {"MLB_FOO": "1"})

    def test_own_patches_file_may_use_page_and_global(self):
        self.make_mod("ours", patches="#global\nset p MLB_P 1\nsite p main 4 22222222 @page:x9 22222222\n")
        self.assertIsNone(self.plan()["p"].problem)

    def test_unreadable_imported_patch_is_left_out(self):
        self.make_mod("theirs", code={"good.patch": "set g MLB_G 0\n"})
        (self.settings.mods / "theirs" / "code" / "bad.patch").write_bytes(b"set b MLB_B 0\n\xff\xfe")
        all_mods = mods.load_all(self.settings)
        sets = codemods.plan(self.settings, all_mods)
        bad = next(c for c in sets if c.file.name == "bad.patch")
        self.assertEqual(bad.problem, "unreadable")
        self.assertEqual(codemods.row_text(bad), "This code mod's file can't be read, so it is left out.")
        codemods.set_switch(self.settings, "theirs", "g", True)
        drop, only = codemods.build_filter(self.settings, all_mods, codemods.plan(self.settings, all_mods), {"theirs"})
        text, _ = patchsets.combine(all_mods, drop=drop, only=only)   # never reads the bad file
        self.assertIn("set g MLB_G 0", text)
        self.assertEqual(codemods.env_values(self.settings, all_mods, {"theirs"}), {"MLB_G": "1"})

    def test_my_code_mods_file_with_spin_and_unknown_lines(self):
        codemods.add_patch(self.settings, "x.patch", "set s MLB_S 0\nsite s main 4 22222222 22222222\n"
                                                    "spin main 10 14\nbogus line\n")
        codemods.add_patch(self.settings, "y.patch", "set t MLB_T 0\nsite t main 4 22222222 22222222\n")
        codemods.set_switch(self.settings, codemods.MY_CODE_MODS, "s", True)
        codemods.set_switch(self.settings, codemods.MY_CODE_MODS, "t", True)
        all_mods = mods.load_all(self.settings)
        sets = {c.name: c for c in codemods.plan(self.settings, all_mods)}
        self.assertEqual((sets["s"].problem, sets["t"].problem), ("lines", None))
        self.assertEqual(codemods.row_text(sets["s"]),
                         "This code mod has lines the game's builder can't read, so it is left out.")
        drop, only = codemods.build_filter(self.settings, all_mods, list(sets.values()), {codemods.MY_CODE_MODS})
        text, _ = patchsets.combine(all_mods, drop=drop, only=only)
        self.assertNotIn("spin", text)
        self.assertNotIn("bogus", text)
        self.assertNotIn("set s ", text)
        self.assertIn("site t main 4", text)

    def test_structure_check(self):
        self.make_mod("theirs", code={"a.patch":
            "set ok MLB_OK 0\nsite ok main 4 22222222 22222222\n"
            "set two MLB_TWO 2\n"                                     # default must be 0 or 1
            "site late main 4 22222222 22222222\nset late MLB_LATE 0\n"   # site before its set
            "set twice MLB_TW 0\nsite twice main 4 22222222 1\nsite twice main 4 22222222 2\n"
            "set word MLB_WORD 0\nsite word main 4 22222222 zzz\n"})
        plan = self.plan()
        self.assertIsNone(plan["ok"].problem)
        for name in ("two", "late", "twice", "word"):
            self.assertEqual(plan[name].problem, "lines", name)

    def test_switched_off_imported_set_not_in_build(self):
        self.make_mod("theirs", code={"a.patch": "set a MLB_A 0\nsite a main 4 22222222 22222222\n"})
        all_mods = mods.load_all(self.settings)
        sets = codemods.plan(self.settings, all_mods)
        drop, only = codemods.build_filter(self.settings, all_mods, sets, {"theirs"})
        self.assertEqual(patchsets.combine(all_mods, drop=drop, only=only), ("", []))
        codemods.set_switch(self.settings, "theirs", "a", True)
        drop, only = codemods.build_filter(self.settings, all_mods, sets, {"theirs"})
        self.assertIn("site a main 4", patchsets.combine(all_mods, drop=drop, only=only)[0])
        drop, only = codemods.build_filter(self.settings, all_mods, sets, set())   # its mod off: out again
        self.assertEqual(patchsets.combine(all_mods, drop=drop, only=only), ("", []))

    def test_failed_set_recorded_against_its_file(self):
        self.make_mod("theirs", code={"a.patch": "set a MLB_A 0\nsite a main 4 22222222 22222222\n"})
        cs = self.plan()["a"]
        codemods.record_failure(self.settings, cs, "main+0x4: the alternatives write different flags")
        cs = self.plan()["a"]
        self.assertEqual(cs.problem, "failed")
        self.assertEqual(codemods.row_text(cs), "It did not build: main+0x4: the alternatives write different flags")
        (self.settings.mods / "theirs" / "code" / "a.patch").write_text(
            "set a MLB_A 0\nsite a main 8 33333333 33333333\n", encoding="utf-8")   # a new file: tried again
        self.assertIsNone(self.plan()["a"].problem)

    def test_forget_imported(self):
        self.make_mod("shared", patches="set a MLB_A 1\n")
        codemods.mark_imported(self.settings, "shared")
        codemods.set_switch(self.settings, "shared", "a", True)
        codemods.forget_imported(self.settings, "shared")
        state = codemods.load_state(self.settings)
        self.assertEqual((state["imported"], state["sets"]), ([], {}))

    def test_culprit_only_blames_a_set_in_the_build(self):
        self.make_mod("theirs", code={"a.patch": "set off MLB_OFF 0\nsite off main 4 22222222 22222222\n"
                                                 "set on MLB_ON 0\nsite on main 4 22222222 1\n"})
        codemods.set_switch(self.settings, "theirs", "on", True)
        sets = codemods.plan(self.settings, mods.load_all(self.settings))
        state = codemods.load_state(self.settings)
        candidates = [(None, None, "main", 4)]   # both sets patch this address; "off" is first in the file
        self.assertEqual(codemods.culprit(sets, candidates, {"theirs"}, state).name, "on")
        self.assertIsNone(codemods.culprit(sets, candidates, set(), state))   # its mod is off: nothing in the build
        codemods.set_switch(self.settings, "theirs", "on", False)
        self.assertIsNone(codemods.culprit(sets, candidates, {"theirs"}, codemods.load_state(self.settings)))

    def test_imported_files_dropped_when_the_file_is_gone(self):
        path = codemods.add_patch(self.settings, "x.patch", "set x MLB_X 0\n")
        self.assertEqual(codemods.load_state(self.settings)["imported_files"], ["x.patch"])
        path.unlink()
        self.plan()
        self.assertEqual(codemods.load_state(self.settings)["imported_files"], [])
        (path.parent / "x.patch").write_text("set x MLB_X 0\n", encoding="utf-8")   # made by hand later: not labelled
        self.assertIsNone(self.plan()["x"].foreign)

    def test_builtin_names_are_taken(self):
        builtin = self.settings.state / "builtin.txt"
        builtin.parent.mkdir(parents=True)
        builtin.write_text("set walk MLB_WALK 1\n", encoding="utf-8")
        self.make_mod("bbb", code={"x.patch": "set walk MLB_W2 0\n"})
        plan = codemods.plan(self.settings, mods.load_all(self.settings),
                             patchsets.Builtin(builtin, "tools/data/patches.txt"))
        self.assertEqual(plan[0].problem, "taken")


class RowTextTests(CodeModsFixture):
    RUNTIME = {"branch": "mod/x", "env_on": {"MLB_BY_RUNTIME": "1"}, "env_off": {"MLB_BY_RUNTIME": "0"}}

    def test_set_with_only_data_lines_says_so(self):
        self.make_mod("ours", patches="set numbers MLB_NUMBERS 1\ndata numbers main 20 fnv64:0011223344556677 0102\n")
        cs = self.plan()["numbers"]
        self.assertTrue(cs.data)
        self.assertEqual(codemods.row_text(cs), codemods.DATA_ONLY)
        self.assertNotEqual(codemods.row_text(cs), codemods.NO_CODE)

    def test_set_the_runtime_switches_says_so(self):
        self.make_mod("ours", {"runtime": self.RUNTIME},
                      patches="set by_runtime MLB_BY_RUNTIME 0\nset empty MLB_EMPTY 0\n")
        plan = self.plan()
        self.assertTrue(plan["by_runtime"].runtime)
        self.assertEqual(codemods.row_text(plan["by_runtime"]), codemods.RUNTIME_ONLY)
        self.assertFalse(plan["empty"].runtime)              # its switch is not one the runtime reads
        self.assertEqual(codemods.row_text(plan["empty"]), codemods.NO_CODE)

    def test_description_falls_back_to_the_mod_name(self):
        self.make_mod("ours", {"description": "Pitchers throw harder. Batters too, sometimes."},
                      patches="#: own: Its own words.\nset own MLB_OWN 1\nset plain MLB_PLAIN 1\n")
        plan = self.plan()
        self.assertEqual(codemods.description(plan["own"]), "Its own words.")
        self.assertEqual(codemods.description(plan["plain"]), "Part of Ours.")   # short: never the mod's paragraph
        self.assertEqual(plan["plain"].description, "")   # what clash messages quote stays the set's own


class SwitchTests(CodeModsFixture):
    def test_patch_sets_default_on_with_mod(self):
        self.make_mod("ours", patches="set a MLB_A 0\n", code={"b.patch": "set b MLB_B 1\n"})
        plan, state = self.plan(), codemods.load_state(self.settings)
        self.assertTrue(codemods.is_on(plan["a"], True, state))
        self.assertFalse(codemods.is_on(plan["a"], False, state))
        self.assertFalse(codemods.is_on(plan["b"], True, state))   # code folder: off until switched on

    def test_set_defaults_honoured_when_asked(self):
        self.make_mod("arcade", {"set_defaults": True}, patches="set a MLB_A 0\nset b MLB_B 1\n")
        plan, state = self.plan(), codemods.load_state(self.settings)
        self.assertFalse(codemods.is_on(plan["a"], True, state))   # its 0 counts: off until switched on
        self.assertTrue(codemods.is_on(plan["b"], True, state))
        self.assertEqual(codemods.env_values(self.settings, mods.load_all(self.settings), {"arcade"}),
                         {"MLB_A": "0", "MLB_B": "1"})
        codemods.set_switch(self.settings, "arcade", "a", True)
        self.assertTrue(codemods.is_on(plan["a"], True, codemods.load_state(self.settings)))

    def test_own_sets_still_start_on(self):
        self.make_mod("ours", {"set_defaults": False}, patches="set a MLB_A 0\n")
        self.make_mod("plain", patches="set c MLB_C 0\n")
        plan, state = self.plan(), codemods.load_state(self.settings)
        self.assertTrue(codemods.is_on(plan["a"], True, state))
        self.assertTrue(codemods.is_on(plan["c"], True, state))

    def test_set_defaults_leaves_guest_sets_off(self):
        self.make_mod("arcade", {"set_defaults": True}, code={"x.patch": "set g MLB_G 1\n"})
        self.assertFalse(codemods.is_on(self.plan()["g"], True, codemods.load_state(self.settings)))

    def test_two_of_our_mods_on_one_site_refused(self):
        self.make_mod("arcade", {"name": "Arcade", "set_defaults": True},
                      patches="#: grav: Balls fall slower.\nset grav MLB_GRAV 0\nsite grav main 4 22222222 d503201f\n")
        self.make_mod("hitting", {"name": "Hitting++"},
                      patches="set fly MLB_FLY 1\nsite fly main 4 22222222 22222222\nset other MLB_O 1\n"
                              "site other main 8 33333333 33333333\n")
        all_mods = mods.load_all(self.settings)
        self.assertIsNone(codemods.site_clash(self.settings, all_mods, {"arcade", "hitting"}))   # grav is off
        codemods.set_switch(self.settings, "arcade", "grav", True)
        self.assertEqual(codemods.site_clash(self.settings, all_mods, {"arcade", "hitting"}),
                         "Arcade and Hitting++ both change the same part of the game's code (\"Balls fall slower.\"; "
                         "fly); switch one of them off.")
        self.assertIsNone(codemods.site_clash(self.settings, all_mods, {"arcade"}))   # Hitting++ off
        codemods.set_switch(self.settings, "hitting", "fly", False)
        self.assertIsNone(codemods.site_clash(self.settings, all_mods, {"arcade", "hitting"}))

    def test_f4_list_leaves_out_a_set_sharing_a_word_with_another_mods_on_set(self):
        # Play refuses both on (site_clash), so the in-game list must not offer the other one: switched on there it
        # would silently do nothing, since the build runs only the first set of a patched word
        self.make_mod("arcade", {"name": "Arcade", "set_defaults": True},
                      patches="set grav MLB_GRAV 0\nsite grav main 4 22222222 d503201f\nset bat MLB_BAT 0\n")
        self.make_mod("hitting", {"name": "Hitting++"},
                      patches="set fly MLB_FLY 1\nsite fly main 4 22222222 22222222\nset other MLB_O 1\n"
                              "site other main 8 33333333 33333333\n")
        all_mods, both = mods.load_all(self.settings), {"arcade", "hitting"}

        def rows(selected=both):
            return [line for line in codemods.cfg_text(self.settings, all_mods, selected).splitlines()
                    if not line.startswith("#")]
        self.assertEqual(rows(), ["bat=0", "fly=1", "other=1"])   # grav shares fly's word: not in the list
        folder = Path(self._tmp.name) / "build"
        folder.mkdir()
        (folder / codemods.CFG).write_text("grav=1\nbat=1\n", encoding="utf-8")   # grav=1 cannot come from the list
        self.assertEqual(codemods.read_back(self.settings, all_mods, both, folder), ["bat on"])
        self.assertNotIn("arcade/grav", codemods.load_state(self.settings)["sets"])
        self.assertEqual(rows({"arcade"}), ["grav=0", "bat=1"])   # Hitting++ off: grav is offered
        codemods.set_switch(self.settings, "hitting", "fly", False)
        codemods.set_switch(self.settings, "arcade", "grav", True)   # the other way round: fly is left out
        self.assertEqual(rows(), ["grav=1", "bat=1", "other=1"])

    def test_one_mod_may_put_two_sets_on_one_site(self):
        self.make_mod("arcade", patches="set a MLB_A 1\nsite a main 4 22222222 d503201f\n"
                                        "set b MLB_B 1\nsite b main 4 22222222 22222222\n")
        self.assertIsNone(codemods.site_clash(self.settings, mods.load_all(self.settings), {"arcade"}))

    def test_imported_sets_default_off_and_labelled(self):
        self.make_mod("shared", {"author": "Sam"}, patches="set a MLB_A 1\n")
        self.make_mod("anon", code={"x.patch": "set b MLB_B 1\n"})
        codemods.mark_imported(self.settings, "shared")
        codemods.mark_imported(self.settings, "anon")
        plan, state = self.plan(), codemods.load_state(self.settings)
        self.assertEqual(plan["a"].foreign, "Made by Sam. This changes the game's code.")
        self.assertEqual(plan["b"].foreign, "Made by someone else. This changes the game's code.")
        self.assertFalse(codemods.is_on(plan["a"], True, state))
        codemods.set_switch(self.settings, "shared", "a", True)
        self.assertTrue(codemods.is_on(plan["a"], True, codemods.load_state(self.settings)))

    def test_switch_stored(self):
        self.make_mod("ours", patches="set a MLB_A 1\nset b MLB_B 1\n")
        codemods.set_switch(self.settings, "ours", "a", False)
        state = codemods.load_state(self.settings)
        self.assertEqual(state["sets"], {"ours/a": False})
        env = codemods.env_values(self.settings, mods.load_all(self.settings), {"ours"})
        self.assertEqual(env, {"MLB_A": "0", "MLB_B": "1"})
        self.assertEqual(codemods.env_values(self.settings, mods.load_all(self.settings), set()),
                         {"MLB_A": "0", "MLB_B": "0"})

    def test_left_out_set_is_never_on(self):
        self.make_mod("ours", patches="set a MLB_A 1\nsite a main 0 99999999 1\n")
        codemods.set_switch(self.settings, "ours", "a", True)
        self.assertEqual(codemods.env_values(self.settings, mods.load_all(self.settings), {"ours"}), {"MLB_A": "0"})

    def test_damaged_state_reads_as_empty(self):
        path = self.settings.state / codemods.STATE_FILE
        path.parent.mkdir(parents=True)
        path.write_text("{not json", encoding="utf-8")
        self.assertEqual(codemods.load_state(self.settings),
                         {"sets": {}, "dials": {}, "game_off": [], "imported": [], "imported_files": [], "startup": [],
                          "failed": {}, "preset": {"sets": {}, "dials": {}, "by": {}}})


DIAL_FILE = ("#: fly: Balls fly.\n#dial fly 1.5 0.5 4 0.25 Power x\nset fly MLB_FLY 0\n"
             "site fly main 0 11111111 $fly:s1 11111111\n")


class DialTests(CodeModsFixture):
    def test_dial_set_kept(self):
        self.make_mod("theirs", code={"a.patch": DIAL_FILE})
        cs = self.plan()["fly"]
        self.assertIsNone(cs.problem)
        self.assertEqual([d["name"] for d in cs.dials], ["fly"])

    def test_bad_dial_line_file_unfit(self):
        self.make_mod("theirs", code={"a.patch": DIAL_FILE + "#dial broken 1 0\nset ok MLB_OK 0\n"})
        plan = self.plan()
        self.assertEqual((plan["fly"].problem, plan["ok"].problem), ("lines", "lines"))

    def test_dial_name_clash_taken(self):
        self.make_mod("ours", patches="#dial fly 1 0 2 1\nset mine MLB_MINE 1\n")
        self.make_mod("theirs", code={"a.patch": DIAL_FILE + "set other MLB_OTHER 0\n"})
        plan = self.plan()
        self.assertEqual((plan["fly"].problem, plan["other"].problem, plan["mine"].problem), ("taken", None, None))

    def test_dial_clash_between_guests_first_wins(self):
        self.make_mod("a_first", code={"a.patch": DIAL_FILE})
        self.make_mod("b_second", code={"b.patch": DIAL_FILE.replace("fly", "fly2").replace("$fly2:s1", "$fly:s1")
                                        + "#dial fly 1 0 2 1\n"})
        plan = self.plan()
        self.assertEqual((plan["fly"].problem, plan["fly2"].problem), (None, "taken"))

    def test_set_dial_clamped_and_stored(self):
        self.make_mod("theirs", code={"a.patch": DIAL_FILE})
        all_mods = mods.load_all(self.settings)
        self.assertEqual(codemods.set_dial(self.settings, all_mods, "theirs", "fly", 9), 4.0)
        self.assertEqual(codemods.set_dial(self.settings, all_mods, "theirs", "fly", 2.25), 2.25)
        state = codemods.load_state(self.settings)
        self.assertEqual(state["dials"], {"theirs/fly": 2.25})
        self.assertEqual(codemods.dial_value(self.plan()["fly"].dials[0], "theirs", state), 2.25)
        self.assertEqual(codemods.dial_value(self.plan()["fly"].dials[0], "theirs", {"dials": {}}), 1.5)

    def test_set_dial_unknown_refused(self):
        self.make_mod("theirs", code={"a.patch": DIAL_FILE})
        all_mods = mods.load_all(self.settings)
        with self.assertRaises(codemods.CodeModError):
            codemods.set_dial(self.settings, all_mods, "theirs", "nope", 1)
        with self.assertRaises(codemods.CodeModError):
            codemods.set_dial(self.settings, all_mods, "theirs", "fly", float("nan"))
        self.assertNotIn("dials", json.loads((self.settings.state / codemods.STATE_FILE).read_text())
                         if (self.settings.state / codemods.STATE_FILE).exists() else {})


class RuntimeGateTests(CodeModsFixture):
    def test_dial_sets_need_a_runtime_with_dials(self):
        self.make_mod("ours", patches="#dial d 1 0 2 1\nset mine MLB_MINE 1\nsite mine main 0 11111111 $d:s1 1\n"
                                      "set plain MLB_PLAIN 1\nsite plain main 4 22222222 1\n")
        self.make_mod("theirs", code={"a.patch": DIAL_FILE})
        with mock.patch("app.codemods.dials_supported", return_value=False):
            plan = self.plan()
        self.assertEqual((plan["mine"].problem, plan["fly"].problem, plan["plain"].problem), ("runtime", "runtime", None))
        self.assertEqual(codemods.row_text(plan["fly"]),
                         "This code mod needs a newer mods runtime, so it is left out.")

    def test_dials_supported_by_files(self):
        root = Path(self._tmp.name)
        player = dataclasses.replace(self.settings, recomp=None, runtime_dir=root / "runtime")
        dev = dataclasses.replace(self.settings, recomp=root / "clone", build_wt=root / "wt")
        (root / "clone" / ".git" / "refs" / "heads").mkdir(parents=True)
        dials = mock.patch("app.codemods.dials_supported", codemods.__dict__["_dials_supported"])
        with dials:
            self.assertFalse(codemods.dials_supported(player))
            self.assertFalse(codemods.dials_supported(dev))
            (root / "runtime" / "recomp").mkdir(parents=True)
            (root / "runtime" / "recomp" / "patches.py").write_text("def dial_word(path, word):\n", encoding="utf-8")
            self.assertTrue(codemods.dials_supported(player))
            (root / "clone" / ".git" / "packed-refs").write_text("abc refs/heads/mod/code-menu\n", encoding="utf-8")
            self.assertTrue(codemods.dials_supported(dev))
            (root / "clone" / ".git" / "packed-refs").unlink()
            (root / "clone" / ".git" / "refs" / "heads" / "mod").mkdir()
            (root / "clone" / ".git" / "refs" / "heads" / "mod" / "code-menu").write_text("abc\n", encoding="utf-8")
            self.assertTrue(codemods.dials_supported(dev))


class CfgTests(CodeModsFixture):
    def setUp(self):
        super().setUp()
        self.make_mod("ours", patches="set mine MLB_MINE 1\nset gone MLB_GONE 1\nsite gone main 0 99999999 1\n")
        self.make_mod("theirs", code={"a.patch": DIAL_FILE + "set later MLB_LATER 0\n"})
        self.make_mod("off", patches="set offset MLB_OFFSET 1\n")
        codemods.set_switch(self.settings, "theirs", "fly", True)
        self.all_mods = mods.load_all(self.settings)
        self.folder = Path(self._tmp.name) / "build"
        self.folder.mkdir()

    def test_cfg_text_lists_built_sets_of_on_mods(self):
        codemods.set_dial(self.settings, self.all_mods, "theirs", "fly", 2)
        text = codemods.cfg_text(self.settings, self.all_mods, {"ours", "theirs"})
        lines = [l for l in text.splitlines() if not l.startswith("#")]
        self.assertEqual(lines, ["mine=1", "fly=1", "dial.fly=2.0"])   # not: left out, switched off guest, mod off
        codemods.write_cfg(self.folder, text)
        self.assertEqual((self.folder / codemods.CFG).read_text(encoding="utf-8"), text)

    def test_read_back_updates_switches_and_dials(self):
        (self.folder / codemods.CFG).write_text("# x\nmine=0\nfly=0\ndial.fly=3.25\n", encoding="utf-8")
        changes = codemods.read_back(self.settings, self.all_mods, {"ours", "theirs"}, self.folder)
        self.assertEqual(changes, ["mine off", "fly off", "fly's dial 3.25"])
        state = codemods.load_state(self.settings)
        self.assertEqual(state["sets"], {"theirs/fly": False, "ours/mine": False})
        self.assertEqual(state["dials"], {"theirs/fly": 3.25})
        self.assertEqual(codemods.read_back(self.settings, self.all_mods, {"ours", "theirs"}, self.folder), [])

    def test_cfg_text_follows_the_launch_env(self):
        text = codemods.cfg_text(self.settings, self.all_mods, {"ours", "theirs"},
                                 env={"MLB_MINE": "0", "MLB_FLY": "1"})
        self.assertIn("mine=0\nfly=1\n", text)

    def test_read_back_ignores_rows_as_written(self):
        # a mod's env forced mine off for this game: the game kept that row, which is no choice of the player's
        written = codemods.cfg_text(self.settings, self.all_mods, {"ours", "theirs"}, env={"MLB_MINE": "0"})
        codemods.write_cfg(self.folder, written)
        self.assertEqual(codemods.read_back(self.settings, self.all_mods, {"ours", "theirs"}, self.folder,
                                            written=written), [])
        self.assertEqual(codemods.load_state(self.settings)["sets"], {"theirs/fly": True})
        (self.folder / codemods.CFG).write_text(written.replace("\nfly=1\n", "\nfly=0\n"), encoding="utf-8")
        self.assertEqual(codemods.read_back(self.settings, self.all_mods, {"ours", "theirs"}, self.folder,
                                            written=written), ["fly off"])

    def test_guest_set_switched_off_in_game_stays_built(self):
        (self.folder / codemods.CFG).write_text("fly=0\n", encoding="utf-8")
        codemods.read_back(self.settings, self.all_mods, {"ours", "theirs"}, self.folder)
        plan = codemods.plan(self.settings, self.all_mods)
        state = codemods.load_state(self.settings)
        fly = next(cs for cs in plan if cs.name == "fly")
        self.assertFalse(codemods.is_on(fly, True, state))
        self.assertTrue(codemods.in_build(fly, {"ours", "theirs"}, state))   # no rebuild, still in the F4 list
        drop, only = codemods.build_filter(self.settings, self.all_mods, plan, {"ours", "theirs"})
        self.assertIn("fly", only[patchsets.path_key(fly.file)])
        self.assertIn("fly=0", codemods.cfg_text(self.settings, self.all_mods, {"ours", "theirs"}))
        codemods.set_switch(self.settings, "theirs", "fly", False)   # chosen on CODE MODS: out of the build
        state = codemods.load_state(self.settings)
        self.assertFalse(codemods.in_build(fly, {"ours", "theirs"}, state))
        (self.folder / codemods.CFG).write_text("fly=1\n", encoding="utf-8")
        codemods.set_switch(self.settings, "theirs", "fly", True)
        (self.folder / codemods.CFG).write_text("fly=0\n", encoding="utf-8")
        codemods.read_back(self.settings, self.all_mods, {"ours", "theirs"}, self.folder)
        (self.folder / codemods.CFG).write_text("fly=1\n", encoding="utf-8")
        codemods.read_back(self.settings, self.all_mods, {"ours", "theirs"}, self.folder)
        self.assertEqual(codemods.load_state(self.settings)["game_off"], [])   # on again in the game: mark gone

    def test_read_back_ignores_unknown_and_left_out(self):
        (self.folder / codemods.CFG).write_text("gone=1\nnobody=1\nlater=1\noffset=0\ndial.fly=x\ndial.zz=1\n"
                                                "fly=1\nbroken line\n", encoding="utf-8")
        self.assertEqual(codemods.read_back(self.settings, self.all_mods, {"ours", "theirs"}, self.folder), [])
        self.assertEqual(codemods.read_back(self.settings, self.all_mods, {"ours", "theirs"},
                                            Path(self._tmp.name) / "missing"), [])


class StartupTests(CodeModsFixture):
    def setUp(self):
        super().setUp()
        self.settings = dataclasses.replace(self.settings, developer_tools=True)   # the box is shown

    def test_startup_text_and_file(self):
        self.assertIsNone(codemods.startup_file(self.settings))
        codemods.set_startup(self.settings, "NoTips", True)
        codemods.set_startup(self.settings, "FastLoad", True)
        path = codemods.startup_file(self.settings)
        lines = path.read_text(encoding="utf-8").splitlines()
        self.assertTrue(lines[0].startswith("#"))
        self.assertEqual([l for l in lines if not l.startswith("#")], ["NoTips", "FastLoad"])
        codemods.set_startup(self.settings, "NoTips", False)
        codemods.set_startup(self.settings, "FastLoad", False)
        self.assertIsNone(codemods.startup_file(self.settings))

    def test_unknown_switch_refused(self):
        with self.assertRaises(codemods.CodeModError):
            codemods.set_startup(self.settings, "Format_C", True)

    def test_every_switch_has_a_sentence(self):
        names = [n for n, _ in codemods.STARTUP_SWITCHES]
        self.assertEqual(len(names), 26)
        self.assertIn("NoTips", names)
        for name, text in codemods.STARTUP_SWITCHES:
            self.assertTrue(text.endswith("."), name)


class MyCodeModsTests(CodeModsFixture):
    def test_add_patch_into_my_code_mods(self):
        path = codemods.add_patch(self.settings, "big hit.patch", "set big MLB_BIG 0\n")
        self.assertEqual(path, self.settings.mods / codemods.MY_CODE_MODS / "code" / "big hit.patch")
        again = codemods.add_patch(self.settings, "big hit.patch", "set big2 MLB_BIG2 0\n")
        self.assertEqual(again.name, "big hit (2).patch")
        plan = self.plan()
        self.assertEqual(plan["big"].foreign, "Added from a file. This changes the game's code.")
        self.assertEqual(plan["big"].mod_name, "My Code Mods")

    def test_add_patch_refuses_non_patch(self):
        for name, text in (("x.txt", "set a A 0\n"), ("x.patch", "no sets here\n"), ("x.patch", "\x00" * 4),
                           ("..\\x.patch", "set a A 0\n")):
            with self.subTest(name=name, text=text):
                if name.startswith(".."):
                    path = codemods.add_patch(self.settings, name, text)
                    self.assertEqual(path.parent, self.settings.mods / codemods.MY_CODE_MODS / "code")
                    continue
                with self.assertRaises(codemods.CodeModError):
                    codemods.add_patch(self.settings, name, text)

    def test_start_own_writes_starter(self):
        path = codemods.start_own(self.settings)
        self.assertEqual(path.parent, self.settings.mods / codemods.MY_CODE_MODS / "code")
        text = path.read_text(encoding="utf-8")
        self.assertTrue(all(not l.strip() or l.startswith("#") for l in text.splitlines()))  # nothing runs yet
        self.assertEqual(patchsets.parse(text), [])
        self.assertNotEqual(codemods.start_own(self.settings), path)
        mod = next(m for m in mods.load_all(self.settings) if m.id == codemods.MY_CODE_MODS)
        self.assertEqual(Path(mod.code), self.settings.mods / codemods.MY_CODE_MODS / "code")


if __name__ == "__main__":
    unittest.main()


class ScreenWordsTests(CodeModsFixture):
    """What CODE MODS shows of a set: a readable name, a version line only when something is wrong, and which mods'
    code mods can't run in this manager at all (MODS shows a sentence for those instead of a switch)."""

    def test_readable_name(self):
        for raw, shown in (("PITCH_JITTER", "Pitch jitter"), ("orbit_shots", "Orbit shots"),
                           ("auto_pci_everyone", "Auto PCI everyone"), ("PITCH_EV", "Pitch EV"),
                           ("pitchShapes", "Pitch shapes"), ("my-first", "My first"), ("X", "X"),
                           ("hr_derby2", "HR derby2"), ("__", "__")):
            with self.subTest(raw):
                self.assertEqual(codemods.readable_name(raw), shown)

    def test_screen_description_own_line_wins_over_the_managers_note(self):
        self.make_mod("ours", patches="#: own: Its own words.\nset own MLB_OWN 1\nset plain MLB_PLAIN 1\n"
                                      "set bare MLB_BARE 1\n")
        self.make_mod("theirs", code={"a.patch": "set plain2 MLB_THEIRS 0\n"})
        notes = {"ours/own": "The manager's words.", "ours/plain": "What plain does.", "theirs/plain2": "Not used."}
        plan = codemods.plan(self.settings, mods.load_all(self.settings))
        shown = {(cs.mod_id, cs.name): codemods.screen_description(cs, notes) for cs in plan}
        self.assertEqual(shown[("ours", "own")], "Its own words.")          # a mod's own #: line always wins
        self.assertEqual(shown[("ours", "plain")], "What plain does.")      # no #: line: the manager's note
        self.assertEqual(shown[("ours", "bare")], "")                       # neither: nothing (no filler)
        self.assertEqual(shown[("theirs", "plain2")], "")                   # someone else's set never gets our notes

    def test_codenotes_file_is_plain_short_and_keyed_by_mod_and_set(self):
        notes = codemods.code_notes()
        self.assertGreaterEqual(len(notes), 20)
        for key, text in notes.items():
            with self.subTest(key):
                self.assertRegex(key, r"^[a-z0-9][a-z0-9-]*/[A-Za-z0-9_]+$")
                self.assertTrue(text.endswith("."))
                self.assertLessEqual(len([s for s in text.split(". ") if s]), 2)
                self.assertLessEqual(len(text), 240)
                self.assertNotRegex(text, r"\b(f_7|0x|MLB_)")               # player words, no code words
        for key in ("pitch-types/pitch_jitter", "perks-plus/perks_umpire", "equipment-plus/pitcher_sleeve",
                    "bug-fixes/debut_audio", "rotation-order/rotation_order", "longer-leash/leash_late_reward",
                    "stuff-ovr/stuff_ovr"):
            self.assertIn(key, notes)

    def test_row_note_is_quiet_when_nothing_is_wrong(self):
        runtime = {"branch": "mod/x", "env_on": {"MLB_BY_RUNTIME": "1"}, "env_off": {"MLB_BY_RUNTIME": "0"}}
        self.make_mod("ours", {"runtime": runtime},
                      patches="set fits MLB_FITS 1\nsite fits main 4 22222222 22222222\n"
                              "set numbers MLB_NUMBERS 1\ndata numbers main 20 fnv64:0011223344556677 0102\n"
                              "set by_runtime MLB_BY_RUNTIME 0\nset empty MLB_EMPTY 0\n"
                              "set off MLB_OFF 1\nsite off main 4 99999999 22222222\n")
        plan = self.plan()
        for name in ("fits", "numbers", "by_runtime"):
            with self.subTest(name):
                self.assertIsNone(codemods.row_note(plan[name]))
        self.assertEqual(codemods.row_note(plan["empty"]), codemods.NO_CODE)
        self.assertEqual(codemods.row_note(plan["off"]), codemods.row_text(plan["off"]))
        self.assertIn("another game version", codemods.row_note(plan["off"]))

    def test_cant_run_mods(self):
        mtsm = "set fly MLB_FLY 0\nsite fly main 0 11111111 $power:s1\n"
        self.make_mod("arcade", code={"a.patch": mtsm + "set far MLB_FAR 0\nsite far main 4 99999999 1\n"})
        self.make_mod("mixed", code={"a.patch": "set good MLB_GOOD 0\nsite good main 4 22222222 1\n"
                                                "set bad MLB_BAD 0\nsite bad main 4 99999999 1\n"})
        self.make_mod("withfiles", {"files": []}, code={"a.patch": "set w MLB_W 0\nsite w main 4 99999999 1\n"})
        (self.settings.mods / "withfiles" / "textures").mkdir()
        self.make_mod("nocode", {})
        all_mods = mods.load_all(self.settings)
        sets = codemods.plan(self.settings, all_mods)
        self.assertEqual(codemods.cant_run_mods(sets, all_mods), {"arcade"})


class CantRunMoreTests(CodeModsFixture):
    def test_fixable_problems_keep_the_switch(self):
        # "taken" or "runtime" sets can run once the other mod goes or the runtime is updated: the mod keeps its switch
        self.make_mod("ours", patches="set fly MLB_FLY 1\n")
        self.make_mod("taker", code={"a.patch": "set fly MLB_OTHER 0\n"})
        self.make_mod("mtsm", code={"a.patch": "set m MLB_M 0\nsite m main 0 11111111 @page:x1\n"})
        all_mods = mods.load_all(self.settings)
        sets = codemods.plan(self.settings, all_mods)
        self.assertEqual({cs.mod_id: cs.problem for cs in sets if cs.mod_id != "ours"}, {"taker": "taken", "mtsm": "mtsm"})
        self.assertEqual(codemods.cant_run_mods(sets, all_mods), {"mtsm"})

    def test_a_set_its_mod_keeps_off(self):
        # Hitting++: a part still being tested has "0" in the mod's own env_on, which wins at the start
        self.make_mod("ours", {"runtime": {"branch": "mod/x", "env_on": {"MLB_DONE": "1", "MLB_TEST": "0"}, "env_off": {}}},
                      patches="set done MLB_DONE 0\nset test MLB_TEST 0\n")
        all_mods, state = mods.load_all(self.settings), codemods.load_state(self.settings)
        plan = codemods.plan(self.settings, all_mods)
        self.assertEqual([(cs.name, cs.kept_off, codemods.is_on(cs, True, state)) for cs in plan],
                         [("done", False, True), ("test", True, False)])
        codemods.set_switch(self.settings, "ours", "test", True)   # stored by an older manager, or in the game's list
        self.assertEqual(codemods.env_values(self.settings, all_mods, {"ours"}), {"MLB_DONE": "1", "MLB_TEST": "0"})
        self.assertIn("test=0\n", codemods.cfg_text(self.settings, all_mods, {"ours"}))

    def test_preset_mod_keeps_its_switch(self):
        self.make_mod("preset", {"code_settings": {"sets": {"ours/x": True}}},
                      code={"a.patch": "set m MLB_M 0\nsite m main 0 11111111 @page:x1\n"})
        all_mods = mods.load_all(self.settings)
        self.assertEqual(codemods.cant_run_mods(codemods.plan(self.settings, all_mods), all_mods), set())

    def test_cant_run_ids_reads_the_plan(self):
        self.make_mod("mtsm", code={"a.patch": "set m MLB_M 0\nsite m main 0 11111111 @page:x1\n"})
        self.assertEqual(codemods.cant_run_ids(self.settings, mods.load_all(self.settings)), {"mtsm"})
