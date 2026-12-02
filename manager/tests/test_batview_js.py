"""web/batview.js (TEXTURES > BATS > ON A BAT): which of the game bat's shapes a texture goes on, and that the page
loads it before create.js, which offers the view only on the BATS tab for a colour texture. Node is needed for the
first test (skipped where it is not installed)."""
import json
import shutil
import subprocess
import unittest
from pathlib import Path

WEB = Path(__file__).resolve().parent.parent / "web"

# the game bat's meshes as models/info lists them (names and colour textures only)
MESHES = [
    {"index": 0, "name": "bat", "colour": "bat_LS_T5-color"},
    {"index": 1, "name": "batGrip_Cross", "colour": None},
    {"index": 2, "name": "batGrip_spiral", "colour": None},
    {"index": 3, "name": "bat_Axe", "colour": "bat_LS_T5-color"},
    {"index": 4, "name": "batGrip_Cross_Axe", "colour": None},
    {"index": 7, "name": "bat_college", "colour": "bat_Victus_Vandal-color"},
    {"index": 8, "name": "bat_collegeRing", "colour": "bat_Marucci_CatX2Comp-color"},
]

HARNESS = r"""
const fs = require("fs");
global.window = {};
eval(fs.readFileSync(process.argv[process.argv.length - 1], "utf8"));
const meshes = JSON.parse(process.argv[process.argv.length - 2]);
const pick = (name) => { const m = window.BatView.meshFor(meshes, name); return m ? m.index : null; };
const grip = (name) => { const g = window.BatView.gripFor(meshes, window.BatView.meshFor(meshes, name)); return g ? g.index : null; };
console.log(JSON.stringify({
  own: pick("BAT_VICTUS_VANDAL-COLOR"), ring: pick("bat_Marucci_CatX2Comp-color"), plain: pick("bat_LS_T5-color"),
  other: pick("bat_SomeBrand-color"), none: window.BatView.meshFor([{ index: 5, name: "x", colour: null }], "a-color"),
  gripPlain: grip("bat_LS_T5-color"), gripOther: grip("bat_SomeBrand-color"),
  fallback: window.BatView.meshFor([{ index: 9, name: "thing", colour: "c-color" }], "a-color").index,
}));
"""


class BatViewTest(unittest.TestCase):
    @unittest.skipUnless(shutil.which("node"), "Node is not installed")
    def test_batview_picks_mesh_by_texture(self):
        out = subprocess.run(["node", "-e", HARNESS, "--", json.dumps(MESHES), str(WEB / "batview.js")],
                             capture_output=True, text=True, timeout=60)
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertEqual(json.loads(out.stdout), {
            "own": 7, "ring": 8, "plain": 0,       # the shape that uses the texture, any case
            "other": 0,                            # a texture no shape names: the plain "bat"
            "none": None, "fallback": 9,           # no colour anywhere: nothing; no "bat": the first with a colour
            "gripPlain": 1, "gripOther": 1})

    def test_batview_loaded_before_create(self):
        page = (WEB / "index.html").read_text(encoding="utf-8")
        self.assertIn('<script src="batview.js" defer></script>', page)
        self.assertLess(page.index("view3d.js"), page.index("batview.js"))
        self.assertLess(page.index("batview.js"), page.index("create.js"))
        create = (WEB / "create.js").read_text(encoding="utf-8")
        self.assertIn('tx.kind === "bats" && !!window.BatView && /-color$/i.test(e.name)', create)
        self.assertIn('"ON A BAT"', create)


if __name__ == "__main__":
    unittest.main()
