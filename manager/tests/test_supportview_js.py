"""web/supportview.js under Node (skipped without it), and that the page has what support.js uses."""
import json
import re
import shutil
import subprocess
import unittest
from pathlib import Path

WEB = Path(__file__).resolve().parent.parent / "web"
HARNESS = r"""
const fs = require("fs");
global.window = {};
const [file, given] = process.argv.slice(-2);
eval(fs.readFileSync(file, "utf8"));
console.log(JSON.stringify(JSON.parse(given).map(([name, args]) => window.SupportView[name](...args))));
"""


class SupportViewTests(unittest.TestCase):
    @unittest.skipUnless(shutil.which("node"), "Node is not installed")
    def test_words(self):
        import time
        when = time.mktime((2026, 12, 23, 4, 38, 0, 0, 0, -1))
        calls = [["size", [16_658_466]], ["size", [240_000]], ["size", [3]], ["size", [0]], ["date", [when]],
                 ["last", [None]], ["last", [{"auto": True, "last": None}]], ["last", [{"auto": False, "last": None}]],
                 ["last", [{"auto": True, "last": {"when": when, "why": "before Fastball was updated"}}]],
                 ["backup", [{"when": when, "yours": True, "why": None, "size": 2e6}]],
                 ["backup", [{"when": when, "yours": False, "why": "before a backup was put back", "size": 2e6}]]]
        run = subprocess.run(["node", "-e", HARNESS, "--", str(WEB / "supportview.js"), json.dumps(calls)], capture_output=True,
                             text=True, encoding="utf-8", timeout=30)
        self.assertEqual(run.returncode, 0, run.stderr)
        day = "23 December 2026, 04:38"
        self.assertEqual(json.loads(run.stdout), [
            "17 MB", "240 KB", "1 KB", "empty", day, "", "None has been made yet.", "None has been made.",
            f"The last one was made on {day}, before Fastball was updated.", [day, "Made with BACK UP PROFILE · 2 MB"],
            [day, "Made by itself, before a backup was put back · 2 MB"]])

    def test_the_page_has_every_part_support_js_uses(self):
        page, code = (WEB / "index.html").read_text(encoding="utf-8"), (WEB / "support.js").read_text(encoding="utf-8")
        for name in set(re.findall(r'\$\("([\w-]+)"\)', code)):
            self.assertIn(f'id="{name}"', page)
        self.assertNotIn('data-open="report"', page)
        self.assertLess(page.index('src="app.js"'), page.index('src="support.js"'))


if __name__ == "__main__":
    unittest.main()
