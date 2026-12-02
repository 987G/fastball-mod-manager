"""HOME's install tag (web/app.js installBadge): a mod that is on but not in the game yet reads "ADDED AT NEXT PLAY",
never "NOT INSTALLED". Runs the function itself under Node; skipped where Node is not installed."""
import json
import re
import shutil
import subprocess
import unittest
from pathlib import Path

APP_JS = Path(__file__).resolve().parent.parent / "web" / "app.js"


def _function(name: str) -> str:
    text = APP_JS.read_text(encoding="utf-8")
    m = re.search(rf"^function {name}\(.*?^}}$", text, re.S | re.M)
    assert m, f"{name} not found in app.js"
    return m.group(0)


@unittest.skipUnless(shutil.which("node"), "Node is not installed")
class InstallBadgeTests(unittest.TestCase):
    def tags(self):
        cases = [[True, True], [True, False], [False, True], [False, False]]
        script = _function("installBadge") + f"\nconsole.log(JSON.stringify({json.dumps(cases)}" \
                                             ".map(([on, inst]) => installBadge(on, inst))));"
        out = subprocess.run(["node", "-e", script], capture_output=True, text=True, encoding="utf-8",
                             timeout=30, check=True)
        return json.loads(out.stdout)

    def test_every_state_reads_right(self):
        on_in, on_out, off_in, off_out = self.tags()
        self.assertEqual(on_in[:2], ["INSTALLED ✓", "ok"])
        self.assertEqual(on_out[:2], ["ADDED AT NEXT PLAY", ""])     # waiting for Play, not broken
        self.assertEqual(off_in[:2], ["REMOVED AT NEXT PLAY", "warn"])
        self.assertIsNone(off_out)                                   # off and out: nothing to say
        self.assertNotIn("NOT INSTALLED", json.dumps(self.tags()))


if __name__ == "__main__":
    unittest.main()
