"""web/progress.js (the progress bar of a long job): what it says for app/progress.py's snapshots, and that an update
changes words and values only, never the elements. Runs under Node with a page of a few lines; skipped without Node."""
import json
import shutil
import subprocess
import unittest
from pathlib import Path

from app import progress

WEB = Path(__file__).resolve().parent.parent / "web"

HARNESS = r"""
const fs = require("fs");
global.window = {};
let writes = 0;
class El {
  constructor(tag, attrs, kids) { this.tag = tag; this.attrs = Object.assign({}, attrs); this.kids = kids; this.style = {}; this.text = "";
    const on = new Set(); this.classList = { toggle: (c, yes) => (yes ? on.add(c) : on.delete(c)), contains: (c) => on.has(c) }; }
  get textContent() { return this.text; }
  set textContent(t) { writes++; this.text = t; }
  setAttribute(k, v) { this.attrs[k] = v; }
  removeAttribute(k) { delete this.attrs[k]; }
}
global.h = (tag, attrs, ...kids) => new El(tag, attrs, kids);
const [file, given] = process.argv.slice(-2);
eval(fs.readFileSync(file, "utf8"));
const J = window.JobProgress, { snapshots, seconds } = JSON.parse(given);
const job = J.make("Updating everything");
const [title, text, bar, count] = job.el.kids;
const look = () => ({ title: title.text, text: text.text, count: count.text, bar: Object.assign({}, bar.attrs),
  moving: bar.classList.contains("moving"), width: bar.kids[0].style.width });
const looks = [look()];
for (const s of snapshots) { job.update(s); looks.push(look()); }
const before = writes;
job.update(snapshots[snapshots.length - 1]);
console.log(JSON.stringify({ looks, again: writes - before, same: job.el.kids[2] === bar, role: title.attrs.role,
  left: seconds.map(J.timeLeft), views: snapshots.map((s) => J.view(s)) }));
"""


def _snapshot(**given) -> dict:
    return dict({"title": "Updating Fastball", "step": 1, "steps": 3, "text": "Downloading Fastball 0.2.2 (MB)",
                 "done": 57.6, "total": 134.2, "left": 236}, **given)


@unittest.skipUnless(shutil.which("node"), "Node is not installed")
class ProgressTests(unittest.TestCase):
    SECONDS = [None, 0, 20, 60, 236, 3540, 3600, 6100]
    SNAPSHOTS = [
        _snapshot(),
        _snapshot(text="Unpacking Fastball 0.2.2", done=None, total=None, left=None),
        _snapshot(text="Compiling", done=1204, total=3646, left=None),
        _snapshot(steps=1, text="Downloading the mods (MB)", done=0.4, total=2.13, left=20),
        _snapshot(text="Downloading Fastball 0.2.2 (MB)", done=134.2, total=134.2, left=0),
    ]

    @classmethod
    def setUpClass(cls):
        run = subprocess.run(["node", "-e", HARNESS, "--", str(WEB / "progress.js"),
                              json.dumps({"snapshots": cls.SNAPSHOTS, "seconds": cls.SECONDS})],
                             capture_output=True, text=True, encoding="utf-8", timeout=30)
        assert run.returncode == 0, run.stderr
        cls.out = json.loads(run.stdout)

    def test_a_count_reads_as_a_sentence_with_its_unit_behind_it(self):
        look = self.out["looks"][1]
        self.assertEqual(look["title"], "Step 1 of 3: Updating Fastball")
        self.assertEqual(look["text"], "Downloading Fastball 0.2.2")     # without "(MB)"
        self.assertEqual(look["count"], "57 of 134 MB · about 4 minutes left")
        self.assertEqual(look["width"], "42.9%")
        self.assertFalse(look["moving"])

    def test_no_count_moves_and_shows_no_number(self):
        for look in (self.out["looks"][0], self.out["looks"][2]):   # before the first report, and unpacking
            self.assertTrue(look["moving"])
            self.assertEqual((look["count"], look["width"]), ("", ""))
            self.assertNotIn("aria-valuenow", look["bar"])
        self.assertEqual(self.out["looks"][0]["title"], "Updating everything")
        self.assertEqual(self.out["looks"][2]["text"], "Unpacking Fastball 0.2.2")

    def test_other_counts(self):
        self.assertEqual(self.out["looks"][3]["count"], "1,204 of 3,646")
        self.assertEqual(self.out["looks"][4]["count"], "0.4 of 2.1 MB · less than a minute left")
        self.assertEqual(self.out["looks"][4]["title"], "Updating Fastball")      # one step: no "Step 1 of 1"
        self.assertEqual(self.out["looks"][5]["count"], "134 of 134 MB")

    def test_the_time_left(self):
        self.assertEqual(self.out["left"], ["", "", "less than a minute left", "about 1 minute left", "about 4 minutes left",
                                            "about 59 minutes left", "about 1 hour left", "about 1 hour 40 minutes left"])

    def test_a_screen_reader_gets_the_values(self):
        bar = self.out["looks"][1]["bar"]
        self.assertEqual((bar["role"], bar["aria-valuemin"], bar["aria-valuenow"], bar["aria-valuemax"]),
                         ("progressbar", "0", "57.6", "134.2"))
        self.assertEqual(bar["aria-label"], "Step 1 of 3: Updating Fastball")
        self.assertEqual(bar["aria-valuetext"], "57 of 134 MB, about 4 minutes left")
        self.assertEqual(self.out["looks"][2]["bar"]["aria-valuetext"], "Unpacking Fastball 0.2.2")
        self.assertEqual(self.out["role"], "status")

    def test_the_same_report_again_touches_nothing(self):
        self.assertTrue(self.out["same"])
        self.assertEqual(self.out["again"], 0)

    def test_it_reads_what_the_manager_really_sends(self):
        job = progress.Progress(3)
        job.step(1, "Updating Fastball")
        job.tell(*progress.megabytes("Downloading Fastball 0.2.2", 57_600_000, 134_200_000))
        self.assertEqual(job.snapshot(), _snapshot(left=None))


class PageTests(unittest.TestCase):
    def test_the_page_loads_it_before_app_js(self):
        page = (WEB / "index.html").read_text(encoding="utf-8")
        for name in ("progress.js", "updateview.js"):
            self.assertLess(page.index(f'src="{name}"'), page.index('src="app.js"'))

    def test_the_moving_bar_stops_with_the_animations(self):
        css = (WEB / "style.css").read_text(encoding="utf-8")
        self.assertIn(".still .job-bar.moving .job-fill", css)
        reduced = css[css.index("@keyframes job-sweep"):]
        self.assertRegex(reduced, r"prefers-reduced-motion: reduce\) \{[^@]*\.job-bar\.moving \.job-fill \{ animation: none")


if __name__ == "__main__":
    unittest.main()
