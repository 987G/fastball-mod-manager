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

    BACK = {"version": "0.2.2", "have": "0.3.0", "steps": ["fastball", "build"], "cannot": None, "download": True,
            "needed": True, "unfinished": False, "split": None, "can_keep": False, "hidden": False}

    def test_going_back(self):
        said = f"Going back to Fastball 0.2.2 stopped: {WHY}"
        needed, free, failed, other, begun, stuck = self.ask(
            ["back", [self.BACK, None]], ["back", [dict(self.BACK, needed=False), None]],
            ["back", [dict(self.BACK, cannot=WHY), {"status": "error", "message": said}]],
            ["back", [dict(self.BACK, cannot=WHY), {"status": "error", "message": "The game did not start."}]],
            ["line", [self.offer(resume=True, back="0.2.2"), None, None]],
            ["line", [self.offer(resume=True, back="0.2.2"), None, {"status": "error", "message": said}]])
        self.assertEqual(needed, {"warn": "", "text": "Your mods need Fastball 0.2.2, and you have the newer 0.3.0, so "
                                                      "PLAY cannot build the game with them."})
        self.assertIn("without them you can keep the version you have", free["text"])
        for title in updateall.TITLES.values():   # also why the manager, the mods or the build stopped it
            why, = self.ask(["back", [self.BACK, {"status": "error", "message": f"{title} stopped: {WHY}"}]])
            self.assertEqual(why["warn"], f"{title} stopped: {WHY}")
        stopped, split = self.ask(["back", [dict(self.BACK, needed=False, unfinished=True), None]],
                                  ["back", [dict(self.BACK, needed=False, split=["0.3.0", "0.2.1"]), None]])
        self.assertEqual(stopped["text"], "Going back to Fastball 0.2.2 is not finished; GO BACK TO FASTBALL 0.2.2 does the "
                                          "rest.")
        self.assertEqual(split["text"], "Your Setup folder has Fastball 0.3.0 and your game was built with 0.2.1; going back "
                                        "puts both on 0.2.2, and Fastball's own window can finish the update instead.")
        self.assertEqual((failed["warn"], other["warn"]), (said, WHY))
        self.assertEqual(begun["text"], "Going back to Fastball 0.2.2 is not finished; FINISH GOING BACK does the rest.")
        self.assertEqual(stuck, {"text": "Going back to Fastball 0.2.2 is not finished.", "warn": said})

    def test_the_question_before_going_back(self):
        whole, copied, rest = self.ask(["backQuestion", [self.BACK, None, False]], ["backQuestion", [self.BACK, None, True]],
                               ["backQuestion", [dict(self.BACK, download=False, steps=["fastball"]), None]])
        self.assertEqual([what for what, _ in whole["steps"]], ["Fastball", "The game with your mods"])
        self.assertIn("Downloads Fastball 0.2.2, puts it in your Setup folder in place of 0.3.0", whole["steps"][0][1])
        self.assertIn("10 to 20 minutes", whole["steps"][0][1])
        self.assertIn("Your saves, settings and mod choices stay as they are", whole["outro"])
        self.assertIn("It is not known whether Fastball 0.2.2 opens every save you made with 0.3.0", whole["saves"])
        self.assertIn("BACK UP PROFILE", whole["saves"])
        self.assertIn("The manager copies your saves first", copied["saves"])
        self.assertNotIn("Downloads", rest["steps"][0][1])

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
        self.assertIn('api("/api/update/all", extra)', self.app)   # {}, or go on without a backup of the saves
        self.assertIn('api("/api/update/all/stop", {})', self.app)
        self.assertIn('api("/api/update/back", { version: b.version, steps: b.steps, ...extra })', self.app)
        self.assertIn('api("/api/update/back/keep", {})', self.app)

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
for (const id of ["update-back", "update-keep"]) el(id, all["update-box"]);
el("settings-back", body);
for (const id of ["newer-text", "newer-update", "newer-restart", "newer-open"]) el(id, all.newer);
const updateJob = { el: all.job, update() {} };
const UpdateView = { line: () => ({ text: "t", warn: "" }), back: () => ({ text: "b", warn: "w" }), version: (v) => v };
let state, busy;
const isBusy = () => busy;
const show = (all_, options = {}) => {
  busy = !!options.busy;
  state = { update_all: all_, go_back: options.back || null, newer_release: options.newer || null, update: options.update || {}, session: {} };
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

    def test_going_back_on_home_and_in_settings(self):
        self.assertEqual(self.page("""
            const b = { version: "0.2.2", have: "0.3.0", needed: true, can_keep: false, hidden: false };
            const seen = () => out.push(["update-box", "update-back", "update-keep", "update-go", "update-stop", "settings-back"]
              .map((id) => (all[id].hidden ? "" : all[id].textContent || id)));
            show(null, { back: b }); seen();
            show(null, { back: { ...b, needed: false, can_keep: true } }); seen();
            show(null, { back: { ...b, needed: false, can_keep: true, hidden: true } }); seen();
            show(offered, { back: b }); seen(); out.push(["text", "note", "warn"].map((id) => all["update-" + id].textContent));
            show({ ...offered, resume: true, back: "0.2.2" }); seen();
            show({ ...offered, running: true, back: "0.2.2" }); seen();
            show(null); seen();"""), [
            ["update-box", "GO BACK TO FASTBALL 0.2.2", "", "", "", "GO BACK TO FASTBALL 0.2.2"],
            ["update-box", "GO BACK TO FASTBALL 0.2.2", "KEEP FASTBALL 0.3.0", "", "", "GO BACK TO FASTBALL 0.2.2"],
            ["", "", "", "", "", "GO BACK TO FASTBALL 0.2.2"],
            ["update-box", "GO BACK TO FASTBALL 0.2.2", "", "UPDATE EVERYTHING", "", "GO BACK TO FASTBALL 0.2.2"],
            ["t", "b", "w"],
            ["update-box", "", "", "FINISH GOING BACK", "STOP GOING BACK", ""],
            ["update-box", "", "", "", "STOP GOING BACK", ""],
            ["", "", "", "", "", ""]])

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
