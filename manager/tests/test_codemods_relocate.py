"""Our own code mods follow the game to another version by the code around their sites (codemods + relocate),
on synthetic NSO modules whose code moved."""
import json
import unittest
from pathlib import Path

from app import codemods, mods, nso, patchsets, relocate
from tests.nso_fixtures import make_nso, words
from tests.test_codemods import CodeModsFixture

SITE = 0x1E210813                     # the site's original word
PLAIN = [0x1E200800 + i for i in range(100)]
OLD = PLAIN[:8] + [SITE] + PLAIN[8:16] + PLAIN[16:24]          # the site at offset 0x20
NEW = PLAIN[24:36] + PLAIN[:8] + [SITE] + PLAIN[8:16]          # 12 words came in front: now at 0x50
LINE = "set fly MLB_FLY 0\nsite fly main 20 1e210813 1e210813 1e210a73  # keep this note\n"


class RelocateTests(CodeModsFixture):
    def use_main(self, ws) -> None:
        (self.exefs / "main").write_bytes(make_nso(words(*ws)))
        nso.forget()

    def signature(self, ws=OLD, at=0x20) -> dict:
        return relocate.signature(words(*ws), at)

    def store(self, mod_id: str, sig: dict, name: str = "fly") -> None:
        path = self.settings.state / codemods.NEAR_FILE
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({mod_id: {relocate.site_key(name, "main", 0x20, SITE): sig}}), encoding="utf-8")

    def test_own_set_moves_with_signature(self):
        self.use_main(NEW)
        self.make_mod("ours", patches=LINE)
        self.store("ours", self.signature())
        all_mods = mods.load_all(self.settings)
        plan = codemods.plan(self.settings, all_mods)
        cs = plan[0]
        self.assertEqual((cs.problem, cs.checked, cs.moved), (None, True, {("main", 0x20): 0x50}))
        self.assertEqual(cs.sites[0][1], 0x50)
        self.assertEqual(codemods.row_text(cs), "Found at a new place in your game version.")
        text, _ = patchsets.combine(all_mods, moves=codemods.moves(plan))
        self.assertIn("site fly main 50 1e210813 1e210813 1e210a73  # keep this note\n", text)
        self.assertNotIn("main 20 ", text)

    def test_guest_set_never_moves(self):
        self.use_main(NEW)
        self.make_mod("theirs", code={"a.patch": LINE})
        self.store("theirs", self.signature())
        cs = self.plan()["fly"]
        self.assertEqual((cs.problem, cs.moved), ("version", {}))
        self.assertEqual(codemods.row_text(cs), "Made for another game version, so it is left out.")

    def test_no_signature_stays_version(self):
        self.use_main(NEW)
        self.make_mod("ours", patches=LINE)
        cs = self.plan()["fly"]
        self.assertEqual((cs.problem, cs.searched), ("version", False))
        self.assertEqual(codemods.row_text(cs), "Made for another game version, so it is left out.")

    def test_signature_not_found_says_so(self):
        self.use_main([0x1E200001] + NEW[1:20] + [0x1E200002] + NEW[21:])   # a neighbour of the site changed
        self.make_mod("ours", patches=LINE)
        self.store("ours", self.signature())
        cs = self.plan()["fly"]
        self.assertEqual((cs.problem, cs.searched), ("version", True))
        self.assertEqual(codemods.row_text(cs), codemods.LOST)

    def test_two_places_not_moved(self):
        self.use_main(NEW + PLAIN[:8] + [SITE] + PLAIN[8:16])
        self.make_mod("ours", patches=LINE)
        self.store("ours", self.signature())
        self.assertEqual(self.plan()["fly"].problem, "version")

    def hooked(self) -> str:
        """A mod with a set of places only, one of a hook only and one of both."""
        return (LINE + "set call MLB_CALL 0\nhook call main 20 1e210813 c_call x0 x19   # C code of the runtime\n"
                "set both MLB_BOTH 0\nsite both main 24 1e200808 1e210a73\nhook both main 28 1e200809 c_both\n"
                "data both main 40 fnv64:0011223344556677 00\npage both 10 00\n")

    def test_a_mod_with_hooks_is_all_or_nothing(self):
        self.use_main(OLD)
        self.make_mod("ours", patches=self.hooked())
        self.assertEqual({n: (cs.problem, cs.checked) for n, cs in self.plan().items()},
                         {"fly": (None, True), "call": (None, True), "both": (None, True)})
        changed = OLD[:10] + [0x1E200777] + OLD[11:]   # one hook's word alone is another in this game
        for name, main in (("moved", NEW), ("one word", changed)):
            with self.subTest(name):
                self.use_main(main)
                self.store("ours", self.signature())   # "fly" could move by itself
                all_mods = mods.load_all(self.settings)
                plan = codemods.plan(self.settings, all_mods)
                self.assertEqual([(cs.problem, cs.moved) for cs in plan], [("version", {})] * 3)
                self.assertEqual(codemods.row_text(plan[1]), "Made for another game version, so it is left out.")
                drop, only = codemods.build_filter(self.settings, all_mods, plan, {"ours"})
                text, _ = patchsets.combine(all_mods, drop=drop, only=only, moves=codemods.moves(plan))
                self.assertEqual([line for line in text.splitlines() if line and not line.startswith("#")], [])

    def test_a_mod_with_hooks_leaves_the_others_alone(self):
        self.use_main(NEW)
        self.make_mod("ours", patches=self.hooked())
        self.make_mod("other", patches="set still MLB_STILL 0\nsite still main 0 %08x 1e210a73\n" % NEW[0])
        self.assertEqual({n: cs.problem for n, cs in self.plan().items()},
                         {"fly": "version", "call": "version", "both": "version", "still": None})

    def test_pc_relative_word_never_moves(self):
        self.use_main(NEW)
        self.make_mod("ours", patches="set fly MLB_FLY 0\nsite fly main 20 1e210813 1e210813 94000010\n")
        self.store("ours", self.signature())
        cs = self.plan()["fly"]
        self.assertEqual((cs.problem, cs.searched), ("version", True))

    def test_dial_word_moves(self):
        self.use_main(NEW)
        self.make_mod("ours", patches="#dial fly 1 0 2 0.5 Fly\nset fly MLB_FLY 0\n"
                                      "site fly main 20 1e210813 1e210813 $fly:s1 1e210a73\n")
        self.store("ours", self.signature())
        self.assertEqual(self.plan()["fly"].moved, {("main", 0x20): 0x50})

    def test_sidecar_signature_used(self):
        self.use_main(NEW)
        self.make_mod("ours", patches=LINE)
        sidecar = {"format": relocate.FORMAT, "sites": {relocate.site_key("fly", "main", 0x20, SITE): self.signature()}}
        (self.settings.mods / "ours" / ("patches.txt" + codemods.NEAR_SUFFIX)).write_text(json.dumps(sidecar),
                                                                                          encoding="utf-8")
        self.assertEqual(self.plan()["fly"].moved, {("main", 0x20): 0x50})

    def test_signatures_recorded_when_fitting(self):
        self.use_main(OLD)
        self.make_mod("ours", patches=LINE)
        self.make_mod("theirs", code={"a.patch": LINE.replace("fly", "far").replace("FLY", "FAR")})
        plan = codemods.plan(self.settings, mods.load_all(self.settings))
        self.assertEqual(codemods.record_near(self.settings, plan), 1)        # guest sets are not recorded
        self.assertEqual(codemods.record_near(self.settings, plan), 0)        # once
        stored = json.loads((self.settings.state / codemods.NEAR_FILE).read_text(encoding="utf-8"))
        self.assertEqual(stored, {"ours": {relocate.site_key("fly", "main", 0x20, SITE): self.signature()}})
        self.use_main(NEW)                                                    # the game updated
        self.assertEqual(self.plan()["fly"].moved, {("main", 0x20): 0x50})

    def test_near_signatures_for_a_sidecar(self):
        self.use_main(OLD)
        sigs = codemods.near_signatures(LINE + "set gone MLB_GONE 0\nsite gone main 24 deadbeef 1\n",
                                        {"main": self.exefs / "main"})
        self.assertEqual(sigs, {relocate.site_key("fly", "main", 0x20, SITE): self.signature()})


    @unittest.skipUnless((Path(__file__).resolve().parent.parent / "tools" / "sign_code.py").is_file(),
                         "tools/sign_code.py is only in the developer copy")
    def test_sign_code_tool_writes_the_sidecar(self):
        import contextlib
        import io
        from tools import sign_code
        self.use_main(OLD)
        self.make_mod("ours", patches=LINE)
        patch = self.settings.mods / "ours" / "patches.txt"
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(sign_code.main([str(patch), str(self.settings.game)]), 0)
        self.use_main(NEW)
        self.assertEqual(self.plan()["fly"].moved, {("main", 0x20): 0x50})   # from the sidecar alone


SITE_B = 0x1E214820                   # a second site's word
# two sites: A (SITE) at 0x20, B at 0x64
OLD2 = PLAIN[:8] + [SITE] + PLAIN[8:16] + PLAIN[16:24] + [SITE_B] + PLAIN[24:32] + PLAIN[32:40]
TWO = "set fly MLB_FLY 0\nsite fly main 20 1e210813 1e210813\nsite fly main 64 1e214820 1e214820\n"
NOP = 0xD503201F


class RelocateSafetyTests(CodeModsFixture):
    def use_main(self, ws) -> None:
        (self.exefs / "main").write_bytes(make_nso(words(*ws)))
        nso.forget()

    def store_all(self, mod_id: str, ws, sites) -> None:
        text = words(*ws)
        sigs = {relocate.site_key(name, "main", at, word): relocate.signature(text, at) for name, at, word in sites}
        path = self.settings.state / codemods.NEAR_FILE
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({mod_id: sigs}), encoding="utf-8")

    def test_fitting_sites_stay_and_others_move(self):
        # B keeps its place and its neighbours; A's place now holds another word and A sits further on
        new = PLAIN[:8] + [0x1E200001] + PLAIN[8:16] + PLAIN[16:24] + [SITE_B] + PLAIN[24:32] + PLAIN[60:64] \
            + PLAIN[:8] + [SITE] + PLAIN[8:16]
        self.use_main(new)
        self.make_mod("ours", patches=TWO)
        self.store_all("ours", OLD2, [("fly", 0x20, SITE), ("fly", 0x64, SITE_B)])
        cs = self.plan()["fly"]
        self.assertEqual(cs.moved, {("main", 0x20): 4 * 46})
        self.assertEqual([s[1] for s in cs.sites], [4 * 46, 0x64])

    def test_fitting_word_in_changed_code_is_not_kept(self):
        # B's word is still at 0x64 but the code around it changed: it is not trusted, and not found elsewhere
        new = PLAIN[50:75] + [SITE_B] + PLAIN[60:68] + PLAIN[:8] + [SITE] + PLAIN[8:16]
        self.use_main(new)
        self.make_mod("ours", patches=TWO)
        self.store_all("ours", OLD2, [("fly", 0x20, SITE), ("fly", 0x64, SITE_B)])
        cs = self.plan()["fly"]
        self.assertEqual((cs.problem, cs.moved, cs.searched), ("version", {}, True))
        self.assertEqual([s[1] for s in cs.sites], [0x20, 0x64])

    def test_fitting_site_without_signature_refused(self):
        new = PLAIN[:8] + [0x1E200001] + PLAIN[8:16] + PLAIN[16:24] + [SITE_B] + PLAIN[24:32] + PLAIN[60:64] \
            + PLAIN[:8] + [SITE] + PLAIN[8:16]
        self.use_main(new)
        self.make_mod("ours", patches=TWO)
        self.store_all("ours", OLD2, [("fly", 0x20, SITE)])          # none for B
        self.assertEqual(self.plan()["fly"].problem, "version")

    def test_one_site_lost_keeps_set_out(self):
        # A is found further on; B moved too but its neighbours changed: the whole set stays out
        new = PLAIN[50:60] + PLAIN[:8] + [SITE] + PLAIN[8:16] + PLAIN[70:78] + [SITE_B] + PLAIN[24:32]
        self.use_main(new)
        self.make_mod("ours", patches=TWO)
        self.store_all("ours", OLD2, [("fly", 0x20, SITE), ("fly", 0x64, SITE_B)])
        plan = codemods.plan(self.settings, mods.load_all(self.settings))
        self.assertEqual((plan[0].problem, plan[0].moved), ("version", {}))
        self.assertEqual(codemods.moves(plan), {})

    def test_pc_relative_original_never_moves(self):
        bl = 0x94000010
        old = PLAIN[:8] + [bl] + PLAIN[8:16]
        self.use_main(PLAIN[30:42] + old)
        self.make_mod("ours", patches="set fly MLB_FLY 0\nsite fly main 20 94000010 d503201f\n")
        self.store_all("ours", old, [("fly", 0x20, bl)])
        cs = self.plan()["fly"]
        self.assertEqual((cs.problem, cs.moved, cs.searched), ("version", {}, True))

    def test_moved_site_on_taken_address_refused(self):
        self.use_main(NEW)                       # A's code is now at 0x50, where another set of ours patches
        self.make_mod("ours", patches=LINE + "set other MLB_OTHER 0\nsite other main 50 1e210813 d503201f\n")
        self.store_all("ours", OLD, [("fly", 0x20, SITE)])
        plan = self.plan()
        self.assertEqual(plan["other"].problem, None)
        self.assertEqual((plan["fly"].problem, plan["fly"].moved), ("version", {}))

    def test_sets_sharing_a_site_move_together(self):
        # two sets of one file at the same word by design (the first switched on runs): they move as one
        self.use_main(NEW)
        both = LINE + "set fly_all MLB_FLY_ALL 0\nsite fly_all main 20 1e210813 d503201f\n"
        self.make_mod("ours", patches=both)
        path = self.settings.state / codemods.NEAR_FILE
        path.parent.mkdir(parents=True, exist_ok=True)
        sig = relocate.signature(words(*OLD), 0x20)
        path.write_text(json.dumps({"ours": {relocate.site_key(n, "main", 0x20, SITE): sig for n in ("fly", "fly_all")}}),
                        encoding="utf-8")
        plan = self.plan()
        self.assertEqual(plan["fly"].moved, {("main", 0x20): 0x50})
        self.assertEqual(plan["fly_all"].moved, {("main", 0x20): 0x50})
        # another file's set at that word is still refused
        self.make_mod("zzz", patches="set fly_z MLB_FLY_Z 0\nsite fly_z main 20 1e210813 d503201f\n")
        path.write_text(json.dumps({"ours": {relocate.site_key(n, "main", 0x20, SITE): sig for n in ("fly", "fly_all")},
                                    "zzz": {relocate.site_key("fly_z", "main", 0x20, SITE): sig}}), encoding="utf-8")
        plan = self.plan()
        self.assertEqual(plan["fly_all"].moved, {("main", 0x20): 0x50})
        self.assertEqual((plan["fly_z"].problem, plan["fly_z"].moved), ("version", {}))

    def test_moved_site_on_built_in_address_refused(self):
        self.use_main(NEW)
        builtin = self.settings.state / "builtin.txt"
        builtin.parent.mkdir(parents=True, exist_ok=True)
        builtin.write_text("set walk MLB_WALK 1\nsite walk main 50 1e210813 d503201f\n", encoding="utf-8")
        self.make_mod("ours", patches=LINE)
        self.store_all("ours", OLD, [("fly", 0x20, SITE)])
        sets = codemods.plan(self.settings, mods.load_all(self.settings), patchsets.Builtin(builtin, "built-in.txt"))
        self.assertEqual((sets[0].problem, sets[0].moved), ("version", {}))

    def test_ambiguous_signature_not_signed(self):
        self.use_main(OLD + OLD)                 # the same code twice in the version it is signed on
        self.make_mod("ours", patches=LINE)
        self.assertEqual(codemods.near_signatures(LINE, {"main": self.exefs / "main"}), {})
        plan = codemods.plan(self.settings, mods.load_all(self.settings))
        self.assertEqual(codemods.record_near(self.settings, plan), 0)

    def test_low_entropy_window_not_signed(self):
        self.use_main([NOP] * 8 + [SITE] + [NOP] * 4 + [0x94000001, 0x94000002, 0x94000003, 0x94000004])
        self.make_mod("ours", patches=LINE)
        self.assertIsNone(relocate.signature(words(*([NOP] * 8 + [SITE] + [NOP] * 8)), 0x20))
        self.assertEqual(codemods.near_signatures(LINE, {"main": self.exefs / "main"}), {})
        plan = codemods.plan(self.settings, mods.load_all(self.settings))
        self.assertEqual(codemods.record_near(self.settings, plan), 0)


class CombineMoveTests(CodeModsFixture):
    def test_combine_unchanged_without_moves(self):
        self.make_mod("ours", patches=LINE + "site fly main 40 22222222 1\n")
        all_mods = mods.load_all(self.settings)
        self.assertEqual(patchsets.combine(all_mods), patchsets.combine(all_mods, moves={}))
        key = patchsets.path_key(self.settings.mods / "ours" / "patches.txt")
        text, _ = patchsets.combine(all_mods, moves={key: {("fly", "main", 0x40): 0x80}})
        self.assertIn("site fly main 20 1e210813 1e210813 1e210a73  # keep this note\n", text)   # untouched
        self.assertIn("site fly main 80 22222222 1\n", text)


if __name__ == "__main__":
    import unittest
    unittest.main()
