"""web/codeview.js (CODE MODS): code mods that can't run here leave the main list for one CAN'T RUN HERE section and
never count in "N OF M ON"; rows show a readable name and no filler lines; MODS and HOME say one sentence instead of
a switch for a mod whose code mods can't run. Node is needed for the first tests (skipped where it is not installed)."""
import json
import re
import shutil
import subprocess
import unittest
from pathlib import Path

WEB = Path(__file__).resolve().parent.parent / "web"

SETS = [
    {"name": "PITCH_JITTER", "label": "Pitch jitter", "mod": "pitch-types", "mod_name": "Pitching++",
     "group": "Pitching++", "by_mod": False, "mod_on": True, "switch": True,
     "description": "Pitches vary like real ones.", "reason": None, "problem": None, "on": True},
    {"name": "hard", "label": "Hard", "mod": "coded", "mod_name": "Coded", "group": "Hitting", "by_mod": True,
     "mod_on": False, "switch": True,
     "description": "Balls fly further.", "reason": "Has no code lines yet.", "problem": None, "on": False},
    {"name": "orbit_shots", "label": "Orbit shots", "mod": "arcade", "mod_name": "Arcade Code Mods",
     "group": "Arcade Code Mods", "mod_on": True, "switch": False,
     "by_mod": False, "description": "Balls leave the bat 3x faster.", "problem": "version",
     "reason": "Made for another game version, so it is left out.", "on": False},
    {"name": "fly", "label": "Fly", "mod": "arcade", "mod_name": "Arcade Code Mods", "group": "Arcade Code Mods",
     "by_mod": False, "mod_on": True, "switch": False,
     "description": "", "problem": "mtsm", "reason": "This code mod needs Mod the Show Manager's own code, so it "
     "can't run here.", "on": False},
    {"name": "PITCH_MIX", "label": "Pitch mix", "mod": "pitch-types", "mod_name": "Pitching++", "group": "Pitching++",
     "by_mod": False, "mod_on": True, "switch": False, "description": "", "reason": None, "problem": None, "on": False},
    {"name": "soft", "label": "Soft", "mod": "coded", "mod_name": "Coded", "group": "Hitting", "by_mod": True,
     "mod_on": False, "switch": True, "description": "", "reason": None, "problem": None, "on": False},
    {"name": "lob", "label": "Lob", "mod": "coded", "mod_name": "Coded", "group": "Coded", "by_mod": False,
     "mod_on": False, "switch": False, "set_by": "Moonshot League", "description": "", "reason": None,
     "problem": None, "on": False},
]

HARNESS = r"""
const fs = require("fs");
global.window = {};
eval(fs.readFileSync(process.argv[process.argv.length - 1], "utf8"));
const sets = JSON.parse(process.argv[process.argv.length - 2]);
const V = window.CodeView;
const parts = V.split(sets);
const secs = V.sections(parts.main);
const names = (list) => list.map((s) => s.name);
const opened = V.readOpen('["coded", 3, "gone"]');
console.log(JSON.stringify({
  main: names(parts.main), cant: names(parts.cant),
  count: V.countText(sets), none: V.countText(sets.filter((s) => s.problem)), title: V.cantTitle(parts.cant.length),
  words: sets.map((s) => V.rowWords(s, !!s.problem)),
  search: [V.matches(sets[0], "pitch jitter"), V.matches(sets[0], "pitch_jitter"), V.matches(sets[0], "orbit")],
  sentence: V.CANT_RUN_MOD,
  sections: secs.map((s) => ({ id: s.id, name: s.name, sets: names(s.sets), summary: V.summary(s) })),
  one: V.summary({ total: 1, on: 1, modOn: true }),
  subgroups: V.subgroups(secs[1]).map((g) => [g.group, names(g.sets)]),
  opened: [...opened], bad: [...V.readOpen("{oops")], empty: [...V.readOpen(null)],
  isOpen: [V.isOpen("coded", opened, "", new Set()), V.isOpen("pitch-types", opened, "", new Set()),
           V.isOpen("pitch-types", opened, "mix", new Set()), V.isOpen("coded", opened, "so", new Set(["coded"]))],
  visible: V.visible(secs, "mix").map((v) => [v.sec.id, names(v.rows)]),
  visibleAll: V.visible(secs, "").map((v) => [v.sec.id, names(v.rows)]),
  visibleMod: V.visible(secs, "pitching++").map((v) => [v.sec.id, names(v.rows)]),
  bulk: secs.map((s) => { const b = V.bulk(s); return b && [b.label, b.on, names(b.targets)]; }),
  bulkOff: V.bulk({ sets: [sets[0]] }).label,
  bulkNone: V.bulk({ sets: [sets[2], sets[6]] }),
  modSwitch: [V.modSwitch(secs[0], [{ id: "pitch-types", name: "Pitching++", on: true }]),
              V.modSwitch(secs[1], [{ id: "coded", name: "Coded", on: false }]),
              V.modSwitch(secs[1], []),
              V.modSwitch(secs[1], [{ id: "coded", name: "Coded", on: true, code_cant_run: true }])],
}));
"""


class CodeViewTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not shutil.which("node"):
            cls.out = None
            return
        run = subprocess.run(["node", "-e", HARNESS, "--", json.dumps(SETS), str(WEB / "codeview.js")],
                             capture_output=True, text=True, encoding="utf-8", timeout=60)
        if run.returncode:
            raise AssertionError(run.stderr)
        cls.out = json.loads(run.stdout)

    def setUp(self):
        if self.out is None:
            self.skipTest("Node is not installed")

    def test_cant_run_sets_leave_the_main_list_and_the_count(self):
        self.assertEqual(self.out["main"], ["PITCH_JITTER", "hard", "PITCH_MIX", "soft", "lob"])
        self.assertEqual(self.out["cant"], ["orbit_shots", "fly"])
        self.assertEqual(self.out["count"], "1 OF 5 ON")   # never "1 OF 7 ON"
        self.assertEqual(self.out["none"], "")
        self.assertEqual(self.out["title"], "CAN'T RUN HERE (2)")

    def test_rows_readable_without_filler(self):
        jitter, hard, orbit, fly = self.out["words"][:4]
        self.assertEqual(jitter, {"name": "Pitch jitter", "by": None, "desc": "Pitches vary like real ones.",
                                  "reason": None})
        self.assertIsNone(hard["by"])   # its mod's section says which mod it is in
        self.assertIsNone(self.out["words"][4]["desc"])   # no description: no filler line
        self.assertEqual(hard["reason"], {"text": "Has no code lines yet.", "warn": False})
        self.assertEqual((orbit["name"], orbit["by"], orbit["desc"]),
                         ("Orbit shots", "in Arcade Code Mods", "Balls leave the bat 3x faster."))
        self.assertTrue(orbit["reason"]["warn"])   # inside CAN'T RUN HERE each row keeps its plain reason
        self.assertIn("can't run here", fly["reason"]["text"])
        self.assertEqual(self.out["search"], [True, True, False])

    def test_one_section_per_mod_with_its_summary(self):
        self.assertEqual(self.out["sections"], [
            {"id": "pitch-types", "name": "Pitching++", "sets": ["PITCH_JITTER", "PITCH_MIX"],
             "summary": "2 code mods · 1 on"},
            {"id": "coded", "name": "Coded", "sets": ["hard", "soft", "lob"],
             "summary": "3 code mods · its mod is off"}])
        self.assertEqual(self.out["one"], "1 code mod · 1 on")
        # a group of its own inside the mod gets a heading; the mod's own name does not
        self.assertEqual(self.out["subgroups"], [["Hitting", ["hard", "soft"]], [None, ["lob"]]])

    def test_open_sections_are_remembered_and_closed_by_default(self):
        self.assertEqual(self.out["opened"], ["coded", "gone"])   # only mod ids are kept
        self.assertEqual((self.out["bad"], self.out["empty"]), ([], []))   # unreadable or missing: all closed
        self.assertEqual(self.out["isOpen"], [True, False, True, False])

    def test_search_opens_sections_with_matches_and_shows_only_matching_rows(self):
        self.assertEqual(self.out["visible"], [["pitch-types", ["PITCH_MIX"]]])
        self.assertEqual(self.out["visibleAll"], [["pitch-types", ["PITCH_JITTER", "PITCH_MIX"]],
                                                  ["coded", ["hard", "soft", "lob"]]])
        self.assertEqual(self.out["visibleMod"], [["pitch-types", ["PITCH_JITTER", "PITCH_MIX"]]])

    def test_all_on_all_off(self):
        self.assertEqual(self.out["bulk"], [["ALL ON", True, ["PITCH_MIX"]],
                                            ["ALL OFF", False, ["hard", "soft"]]])   # a held switch is left alone
        self.assertEqual(self.out["bulkOff"], "ALL OFF")
        self.assertIsNone(self.out["bulkNone"])   # nothing it could switch: no button

    def test_section_header_switches_the_mod_itself(self):
        on, off, missing, cant = self.out["modSwitch"]
        self.assertEqual(on, {"id": "pitch-types", "on": True, "label": "ON",
                              "title": "Pitching++ is on: click to switch the whole mod off."})
        self.assertEqual(off, {"id": "coded", "on": False, "label": "OFF",
                               "title": "Coded is off: click to switch the whole mod on."})
        self.assertIsNone(missing)   # a mod the list doesn't have: no switch
        self.assertIsNone(cant)      # a mod whose code can't run here has no switch on MODS either

    def test_mods_row_sentence(self):
        self.assertEqual(self.out["sentence"], "None of its code mods can run here now.")


class CodeViewPageTest(unittest.TestCase):
    """app.js uses codeview.js for the section, the count and the rows (no Node needed)."""

    @classmethod
    def setUpClass(cls):
        cls.page = (WEB / "index.html").read_text(encoding="utf-8")
        cls.app = (WEB / "app.js").read_text(encoding="utf-8")

    def test_loaded_before_app(self):
        self.assertIn('<script src="codeview.js"></script>', self.page)
        self.assertLess(self.page.index("codeview.js"), self.page.index('src="app.js"'))

    def test_app_draws_the_section_collapsed_and_remembers_it(self):
        self.assertIn("CodeView.split(", self.app)
        self.assertIn("CodeView.countText(", self.app)
        self.assertIn("CodeView.cantTitle(", self.app)
        self.assertRegex(self.app, r'localStorage\.getItem\(CANT_KEY\) === "open"')   # closed unless opened before
        self.assertNotIn('"No description."', self.app.split("// ---- CODE MODS")[1])
        self.assertNotIn('"in " + s.mod_name', self.app)

    def test_app_draws_mod_sections(self):
        code = self.app.split("// ---- CODE MODS")[1]
        for name in ("sections", "summary", "subgroups", "visible", "isOpen", "readOpen", "bulk"):
            self.assertTrue(f"CodeView.{name}(" in code, name)
        self.assertRegex(code, r"localStorage\.getItem\(SECTIONS_KEY\)")
        self.assertRegex(code, r"localStorage\.setItem\(SECTIONS_KEY")
        self.assertIn('"aria-expanded"', code)
        self.assertIn('"aria-controls"', code)

    def test_mods_and_home_rows_offer_no_switch(self):
        self.assertEqual(len(re.findall(r"mod\.code_cant_run", self.app)) >= 4, True)
        self.assertIn("CodeView.CANT_RUN_MOD", self.app)


if __name__ == "__main__":
    unittest.main()
