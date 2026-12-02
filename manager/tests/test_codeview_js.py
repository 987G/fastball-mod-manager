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
    {"name": "PITCH_JITTER", "label": "Pitch jitter", "mod_name": "Pitching++", "group": "Pitching++", "by_mod": False,
     "description": "", "reason": None, "problem": None, "on": True},
    {"name": "hard", "label": "Hard", "mod_name": "Coded", "group": "Hitting", "by_mod": True,
     "description": "Balls fly further.", "reason": "Has no code lines yet.", "problem": None, "on": False},
    {"name": "orbit_shots", "label": "Orbit shots", "mod_name": "Arcade Code Mods", "group": "Arcade Code Mods",
     "by_mod": False, "description": "Balls leave the bat 3x faster.", "problem": "version",
     "reason": "Made for another game version, so it is left out.", "on": False},
    {"name": "fly", "label": "Fly", "mod_name": "Arcade Code Mods", "group": "Arcade Code Mods", "by_mod": False,
     "description": "", "problem": "mtsm", "reason": "This code mod needs Mod the Show Manager's own code, so it "
     "can't run here.", "on": False},
]

HARNESS = r"""
const fs = require("fs");
global.window = {};
eval(fs.readFileSync(process.argv[process.argv.length - 1], "utf8"));
const sets = JSON.parse(process.argv[process.argv.length - 2]);
const V = window.CodeView;
const parts = V.split(sets);
console.log(JSON.stringify({
  main: parts.main.map((s) => s.name), cant: parts.cant.map((s) => s.name),
  count: V.countText(sets), none: V.countText(sets.filter((s) => s.problem)), title: V.cantTitle(parts.cant.length),
  words: sets.map((s) => V.rowWords(s, !!s.problem)),
  search: [V.matches(sets[0], "pitch jitter"), V.matches(sets[0], "pitch_jitter"), V.matches(sets[0], "orbit")],
  sentence: V.CANT_RUN_MOD,
}));
"""


class CodeViewTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not shutil.which("node"):
            cls.out = None
            return
        run = subprocess.run(["node", "-e", HARNESS, "--", json.dumps(SETS), str(WEB / "codeview.js")],
                             capture_output=True, text=True, timeout=60)
        if run.returncode:
            raise AssertionError(run.stderr)
        cls.out = json.loads(run.stdout)

    def setUp(self):
        if self.out is None:
            self.skipTest("Node is not installed")

    def test_cant_run_sets_leave_the_main_list_and_the_count(self):
        self.assertEqual(self.out["main"], ["PITCH_JITTER", "hard"])
        self.assertEqual(self.out["cant"], ["orbit_shots", "fly"])
        self.assertEqual(self.out["count"], "1 OF 2 ON")   # never "1 OF 4 ON"
        self.assertEqual(self.out["none"], "")
        self.assertEqual(self.out["title"], "CAN'T RUN HERE (2)")

    def test_rows_readable_without_filler(self):
        jitter, hard, orbit, fly = self.out["words"]
        self.assertEqual(jitter, {"name": "Pitch jitter", "by": None, "desc": None, "reason": None})
        self.assertEqual(hard["by"], "in Coded")   # under another heading: which mod it is in still shows
        self.assertEqual(hard["reason"], {"text": "Has no code lines yet.", "warn": False})
        self.assertEqual((orbit["name"], orbit["by"], orbit["desc"]),
                         ("Orbit shots", "in Arcade Code Mods", "Balls leave the bat 3x faster."))
        self.assertTrue(orbit["reason"]["warn"])   # inside CAN'T RUN HERE each row keeps its plain reason
        self.assertIn("can't run here", fly["reason"]["text"])
        self.assertEqual(self.out["search"], [True, True, False])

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

    def test_mods_and_home_rows_offer_no_switch(self):
        self.assertEqual(len(re.findall(r"mod\.code_cant_run", self.app)) >= 4, True)
        self.assertIn("CodeView.CANT_RUN_MOD", self.app)


if __name__ == "__main__":
    unittest.main()
