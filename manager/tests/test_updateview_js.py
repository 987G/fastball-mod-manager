"""web/updateview.js (UPDATE EVERYTHING on HOME): the line, the failure in full, and the question that lists only the
steps that will run. Runs under Node (skipped without it); how app.js uses it is read from the file."""
import json
import re
import shutil
import subprocess
import unittest
from pathlib import Path

from app import updateall

WEB = Path(__file__).resolve().parent.parent / "web"
NEWER = {"release": "2026.12.30", "fastball": "0.3.0+1a2b3c4", "fastball_changed": True, "page": "x"}
WHY = "The drive C: has 1.2 GB free and the update needs 4 GB; free some space, then try again."

HARNESS = r"""
const fs = require("fs");
global.window = {};
const [file, given] = process.argv.slice(-2);
eval(fs.readFileSync(file, "utf8"));
const V = window.UpdateView;
console.log(JSON.stringify(JSON.parse(given).map(([name, args]) => V[name](...args))));
"""


@unittest.skipUnless(shutil.which("node"), "Node is not installed")
class UpdateViewTests(unittest.TestCase):
    def ask(self, *calls):
        run = subprocess.run(["node", "-e", HARNESS, "--", str(WEB / "updateview.js"), json.dumps(calls)],
                             capture_output=True, text=True, encoding="utf-8", timeout=30)
        self.assertEqual(run.returncode, 0, run.stderr)
        return json.loads(run.stdout)

    @staticmethod
    def offer(**given):
        return dict({"steps": ["manager", "fastball", "mods", "build"], "cannot": None, "resume": False}, **given)

    def test_the_offer(self):
        idle = {"status": "idle", "message": ""}
        out = self.ask(["line", [self.offer(), NEWER, idle]],
                       ["line", [self.offer(), dict(NEWER, fastball_changed=False), idle]],
                       ["line", [self.offer(steps=["fastball"]), None, idle]],
                       ["line", [self.offer(cannot=WHY), NEWER, idle]])
        self.assertEqual(out[0], {"text": "Release 2026.12.30 is out and needs Fastball 0.3.0.", "warn": ""})
        self.assertEqual(out[1]["text"], "Release 2026.12.30 is out.")
        self.assertEqual(out[2]["text"], "Your mods need another version of Fastball than the one you have.")
        self.assertEqual(out[3]["warn"], WHY)

    def test_every_steps_failure_shows_in_full(self):
        for title in updateall.TITLES.values():
            said = f"{title} stopped: {WHY}"
            line, again = self.ask(
                ["line", [self.offer(resume=True), NEWER, {"status": "error", "message": said}]],
                ["line", [self.offer(resume=True, cannot=WHY), NEWER, {"status": "error", "message": said}]])
            self.assertEqual(line, {"text": "The update is not finished.", "warn": said})
            self.assertEqual(again["warn"], said)        # the same reason is not said twice

    def test_a_failure_to_go_on_at_start_shows_in_full(self):
        for said in ("The update could not go on (OSError: x).",
                     "The update that was begun could not go on, because it cannot be read; try again."):
            line, = self.ask(["line", [self.offer(resume=True), NEWER, {"status": "error", "message": said}]])
            self.assertEqual(line["warn"], said)

    def test_another_jobs_error_is_not_the_updates(self):
        line, = self.ask(["line", [self.offer(resume=True, cannot=WHY), NEWER,
                                   {"status": "error", "message": "MLB The Show 26 did not start."}]])
        self.assertIn("GO ON UPDATING", line["text"])
        self.assertEqual(line["warn"], WHY)

    def test_the_question_lists_only_what_will_run(self):
        whole, manager, rest = self.ask(["question", [["manager", "fastball", "mods", "build"], NEWER]],
                                        ["question", [["manager"], NEWER]], ["question", [["fastball", "build"], None]])
        self.assertEqual([what for what, _ in whole["steps"]],
                         ["The manager", "Fastball", "Your mods", "The game with your mods"])
        self.assertIn("release 2026.12.30", whole["steps"][0][1])
        self.assertIn("closes and opens again by itself, then goes on", whole["steps"][0][1])
        self.assertIn("10 to 20 minutes", whole["steps"][1][1])
        self.assertTrue(manager["steps"][0][1].endswith("opens again by itself."))
        self.assertNotIn("Close the game", manager["outro"])
        self.assertEqual([what for what, _ in rest["steps"]], ["Fastball", "The game with your mods"])
        self.assertNotIn("closes", json.dumps(rest))
        self.assertIn("Close the game and Fastball's window first.", rest["outro"])


class WiringTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = (WEB / "app.js").read_text(encoding="utf-8")

    def test_the_buttons_call_the_managers_routes(self):
        self.assertIn('api("/api/update/all", {})', self.app)
        self.assertIn('api("/api/update/all/stop", {})', self.app)

    def test_the_restart_shows_the_updating_screen(self):
        self.assertIn("state.update_all.restarting) { showUpdating(); return; }", self.app)
        self.assertEqual(self.app.count('$("gone-title").textContent = "UPDATING"'), 1)   # one screen for both ways
        self.assertIn("If it does not open within a few minutes, start it yourself.", self.app)


# app.js's own functions on a page of bare elements: enough for what is shown, disabled and focused.
PAGE = r"""
const all = {};
const el = (id, parent) => (all[id] = { id, parent, hidden: false, disabled: false, textContent: "", title: "",
  focus() { document.activeElement = this; },
  contains(other) { for (let e = other; e; e = e.parent) if (e === this) return true; return false; },
  closest(selector) {
    const fits = (e) => selector.split(",").some((s) => (s.trim() === "[hidden]" ? e.hidden : s.trim() === "#" + e.id));
    for (let e = this; e; e = e.parent) if (fits(e)) return e;
    return null;
  } });
const $ = (id) => all[id];
const body = el("body");
const document = { activeElement: body, body, querySelector: (s) => (s === "#nav .pill.active" ? all.pill : null) };
for (const id of ["pill", "update-box", "newer", "settings-update", "settings-update-warn"]) el(id, body);
for (const id of ["update-text", "update-warn", "update-note", "update-go", "update-stop", "update-open", "job"])
  el(id, all["update-box"]);
for (const id of ["newer-text", "newer-update", "newer-restart", "newer-open"]) el(id, all.newer);
const updateJob = { el: all.job, update() {} };
const UpdateView = { line: () => ({ text: "t", warn: "" }), version: (v) => v };
let state, busy;
const isBusy = () => busy;
const show = (all_, options = {}) => {
  busy = !!options.busy;
  state = { update_all: all_, newer_release: options.newer || null, update: options.update || {}, session: {} };
  renderNewer();
};
const offered = { steps: ["fastball"], cannot: null, resume: false, running: false, stopping: false };
"""


@unittest.skipUnless(shutil.which("node"), "Node is not installed")
class PageTests(unittest.TestCase):
    def page(self, script):
        app = (WEB / "app.js").read_text(encoding="utf-8")
        found = [re.search(rf"^function {name}\(.*?^}}$", app, re.S | re.M)
                 for name in ("renderNewer", "drawNewer", "keepFocus", "renderUpdateAll")]
        code = PAGE + "\n".join(m.group(0) for m in found if m) + "\nconst out = [];\n" + script
        run = subprocess.run(["node", "-e", code + "\nconsole.log(JSON.stringify(out));"], capture_output=True, text=True,
                             encoding="utf-8", timeout=30)
        self.assertEqual(run.returncode, 0, run.stderr)
        return json.loads(run.stdout)

    def test_the_download_page_stays_after_a_failed_manager_step(self):
        self.assertEqual(self.page("""
            const n = { release: "2026.12.30", fastball: "0.3.0" };
            for (const u of [offered, { ...offered, resume: true }, { ...offered, running: true }]) {
              show(u, { newer: n }); out.push(all["update-open"].hidden);
            }
            show({ ...offered, resume: true }); out.push(all["update-open"].hidden);"""), [False, False, True, True])

    def test_the_focus_never_falls_off_the_page(self):
        self.assertEqual(self.page("""
            const from = (id, ...args) => { $(id).focus(); show(...args); out.push(document.activeElement.id); };
            const start = () => show(offered);
            start(); from("update-go", offered);                                 // nothing happened to it
            start(); from("update-go", { ...offered, running: true });           // the box is still there and says it
            start(); from("update-stop", { ...offered, resume: true, running: true, stopping: true });
            start(); from("update-go", null);                                    // the box is gone
            start(); from("update-box", null);
            start(); from("settings-update", { ...offered, running: true }, { busy: true });
            start(); from("settings-update", null);
            const n = { newer: { release: "x", fastball: "y" } };
            show(null, n); from("newer-update", null, { ...n, busy: true });
            show(null, n); from("newer-update", offered, n);
            show(null, n); from("pill", offered, n);"""),
            ["update-go", "update-box", "update-box", "pill", "pill", "pill", "pill", "pill", "pill", "pill"])


class StatusTests(unittest.TestCase):
    def test_a_long_status_line_scrolls_also_with_the_keys(self):
        css = (WEB / "style.css").read_text(encoding="utf-8")
        rule = re.search(r"^\.status\.wrap \.status-text \{(.*?)\}", css, re.S | re.M).group(1)
        self.assertIn("max-height: 30vh", rule)
        self.assertIn("overflow-y: auto", rule)
        app = (WEB / "app.js").read_text(encoding="utf-8")
        self.assertIn('ev.target.matches("pre.log, .status-text")', app)   # Up and Down scroll it
        self.assertIn('.actionbar .status-text[tabindex]', app)            # and the arrow keys reach it


if __name__ == "__main__":
    unittest.main()
