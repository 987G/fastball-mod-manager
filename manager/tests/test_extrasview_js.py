"""SETTINGS > OFFLINE EXTRAS on the page: web/extrasview.js (which choice is shown, what a choice changes with it, the
notes and the question's words) runs under Node, and so do app.js's own functions for it, on a page of bare elements."""
import json
import re
import shutil
import subprocess
import unittest
from pathlib import Path

from app import extras

WEB = Path(__file__).resolve().parent.parent / "web"
SETUP = "Choose the Fastball setup folder in SETTINGS (Setup folder) first; it makes these changes."
FAILED = "The card list could not be downloaded. For now the equipment is earned from packs."

HARNESS = r"""
const fs = require("fs");
global.window = {};
const [file, given] = process.argv.slice(-2);
eval(fs.readFileSync(file, "utf8"));
const V = window.ExtrasView;
console.log(JSON.stringify(JSON.parse(given).map(([name, args]) => (typeof V[name] === "function" ? V[name](...args) : V[name]))));
"""


def node(code: str, *args: str) -> list:
    run = subprocess.run(["node", "-e", code, "--", *args], capture_output=True, text=True, encoding="utf-8", timeout=30)
    if run.returncode:
        raise AssertionError(run.stderr)
    return json.loads(run.stdout)


def ask(*calls) -> list:
    return node(HARNESS, str(WEB / "extrasview.js"), json.dumps(calls))


def has(equipment="game", dd=False, **more) -> dict:
    """What /api/state says."""
    return dict({"equipment": equipment, "diamond_dynasty": dd, "cannot": None, "unlocks_at_play": False, "unfinished": False,
                 "failed": None, "running": False, "stopping": False}, **more)


def want(equipment="game", dd=False, **more) -> dict:
    return dict({"equipment": equipment, "diamond_dynasty": dd}, **more)


@unittest.skipUnless(shutil.which("node"), "Node is not installed")
class ExtrasViewTests(unittest.TestCase):
    def test_the_choices_are_the_managers(self):
        choices, = ask(["CHOICES", []])
        self.assertEqual([c[0] for c in choices["equipment"]], list(extras.EQUIPMENT))
        self.assertEqual([c[0] for c in choices["diamond_dynasty"]], [False, True])
        for _value, name, says in choices["equipment"] + choices["diamond_dynasty"]:
            self.assertTrue(name)
            self.assertRegex(says, r"\A[A-Z][^.]*\.\Z")   # one sentence

    def test_what_is_shown_as_chosen(self):
        for found, shown in ((has(), want()), (has("packs", True), want("packs", True)),
                             (has("game", unlocks_at_play=True), want("owned")),   # what the player has chosen
                             (has("packs", True, unlocks_at_play=True), want("owned", True))):
            with self.subTest(found):
                self.assertEqual(ask(["present", [found]]), [shown])

    def test_diamond_dynasty_moves_the_equipment_and_gives_it_back(self):
        moved, = ask(["pick", [want(), "diamond_dynasty", True]])
        self.assertEqual(moved, want("packs", True, moved=True))
        back, kept, chosen = ask(["pick", [moved, "diamond_dynasty", False]], ["pick", [moved, "diamond_dynasty", True]],
                                 ["pick", [moved, "equipment", "owned"]])
        self.assertEqual(back, want("game", False, moved=False))
        self.assertEqual(kept, moved)
        self.assertEqual(chosen, want("owned", True, moved=False))
        self.assertEqual(ask(["pick", [chosen, "diamond_dynasty", False]]), [want("owned", False, moved=False)])
        self.assertEqual(ask(["pick", [want("owned"), "diamond_dynasty", True]]), [want("owned", True, moved=False)])

    def test_whether_something_differs(self):
        waiting = has("packs", unlocks_at_play=True)
        for found, wanted, differs in (
                (has(), want(), False), (has(), want("owned"), True), (has("packs"), want("packs", True), True),
                (waiting, want("owned"), False), (waiting, want("packs"), True), (waiting, want("game"), True),
                (has(unfinished=True), want(), True), (has(unfinished=True), want("packs"), True),   # CHANGE finishes it
                (has("game", True, unfinished=True), want("game", True), False),   # not possible
                (has("game", True, unfinished=True), want(), True)):
            with self.subTest(found=found, wanted=wanted):
                self.assertEqual(ask(["differs", [found, wanted]]), [differs])

    def test_the_note(self):
        moved = want("packs", True, moved=True)
        nothing, was_moved, waiting, waiting_blocked, playing, busy, unchanged = ask(
            ["note", [has(), want(), "idle"]], ["note", [has(), moved, "idle"]],
            ["note", [has(unlocks_at_play=True), want("owned"), "idle"]],
            ["note", [has(unlocks_at_play=True, cannot=SETUP), want("owned"), "idle"]],
            ["note", [has(), want("owned"), "running"]], ["note", [has(), want("owned"), "building"]],
            ["note", [has(), want(), "building"]])
        self.assertEqual((nothing, unchanged), ("", ""))
        self.assertEqual(was_moved, "Diamond Dynasty needs the added equipment, so the equipment is now on Earn it from "
                                    "packs.")
        self.assertEqual(waiting, "The equipment is not unlocked in the game yet; your next PLAY unlocks it.")
        self.assertEqual(waiting_blocked, "The equipment is not unlocked in the game yet.")
        self.assertEqual(playing, "Close the game first; then you can change this.")
        self.assertEqual(busy, "You can change this as soon as the manager is done with what it is doing.")

    def test_the_note_of_a_half_done_change(self):
        half, dynasty = has(unfinished=True), has("game", True, unfinished=True)
        left = "Parts of the added equipment or its packs are still in the game."
        self.assertEqual(ask(
            ["note", [half, want(), "idle"]], ["note", [half, want("packs"), "idle"]],
            ["note", [dict(half, cannot=SETUP), want(), "idle"]], ["note", [half, want(), "running"]],
            ["note", [dict(half, unlocks_at_play=True), want("owned"), "idle"]],
            ["note", [dynasty, want("game", True), "idle"]], ["note", [dynasty, want("packs", True), "idle"]]), [
                left + " CHANGE takes them out.", "", left, left + " Close the game first; then you can change this.",
                "The equipment is not unlocked in the game yet; your next PLAY unlocks it.",
                "Diamond Dynasty is on, but the equipment it needs is not in the game. Choose what you want, then press "
                "CHANGE.", ""])

    def test_the_question_of_a_half_done_change(self):
        for more in ({}, {"unlocks_at_play": True}):
            self.assertEqual(ask(["question", [has(unfinished=True, **more), want()]]), [[
                "This takes what is left of the added equipment and its packs out of every Road to the Show save: you have "
                "only the items the game itself gives you. What your packs gave you comes back when you turn them on again.",
                "Close the game and Fastball's window first."]])

    def test_what_went_wrong_is_said_once(self):
        self.assertEqual(ask(["warn", [has()]], ["warn", [has(cannot=SETUP)]], ["warn", [has(failed=FAILED)]],
                             ["warn", [has(failed=FAILED, cannot=SETUP)]], ["warn", [has(failed=SETUP, cannot=SETUP)]]),
                         ["", SETUP, FAILED, f"{FAILED} {SETUP}", SETUP])

    def test_the_question_says_what_happens_to_the_equipment(self):
        saves = "in every Road to the Show save"
        for found, wanted, parts, without in (
                (has("packs"), want("owned"), ["This unlocks every equipment item " + saves], ["Diamond Dynasty"]),
                (has("game"), want("owned"), ["This unlocks every equipment item " + saves, "few minutes"], ["locks the"]),
                (has("owned"), want("packs"), ["This locks the equipment " + saves, "from packs"], ["Diamond Dynasty"]),
                (has("game"), want("packs"), ["locked", saves, "from packs"], ["Diamond Dynasty"]),
                (has("owned"), want("game"), ["locks the equipment " + saves], ["Diamond Dynasty"]),
                (has("packs"), want("game"), ["out of every Road to the Show save"], ["Diamond Dynasty"]),
                (has("owned"), want("owned", True), ["stays unlocked", "about 40 minutes", "about 1 GB"], ["This locks"]),
                (has("packs"), want("packs", True), ["about 40 minutes", "about 1 GB"], ["locks the"]),
                (has("game"), want("packs", True), ["locked", saves, "about 40 minutes"], []),
                (has("packs", True), want("packs"), ["off", "Your team and the downloads are kept"], ["40 minutes"]),
                (has("owned", True), want("packs"), ["This locks the equipment", "Your team and the downloads are kept"], [])):
            with self.subTest(found=found, wanted=wanted):
                lines, = ask(["question", [found, wanted]])
                text = " ".join(lines)
                for part in parts:
                    self.assertIn(part, text)
                for part in without:
                    self.assertNotIn(part, text)
                self.assertIn("Close the game and Fastball's window first.", lines[-1])

    def test_the_question_when_the_next_play_was_to_unlock_and_diamond_dynasty_changes(self):
        for dd in (True, False):
            lines, = ask(["question", [has("packs", not dd, unlocks_at_play=True), want("packs", dd)]])
            self.assertEqual(lines[0], "The equipment stays locked in every Road to the Show save: the next PLAY no longer "
                                       "unlocks it.")
            self.assertIn(f"turns Diamond Dynasty offline {'on' if dd else 'off'}", lines[1])
            self.assertEqual(len(lines), 3)
        lines, = ask(["question", [has("packs", False), want("packs", True)]])
        self.assertEqual(lines[0], "You go on earning your equipment from packs.")

    def test_the_question_when_only_the_next_play_changes(self):
        lines, = ask(["question", [has("packs", True, unlocks_at_play=True), want("packs", True)]])
        self.assertEqual(lines, ["The equipment stays locked in every Road to the Show save: the next PLAY no longer "
                                 "unlocks it. Nothing else changes."])
        lines, = ask(["question", [has("game", unlocks_at_play=True), want("game")]])
        self.assertEqual(lines, ["The equipment stays as the game has it in every Road to the Show save: the next PLAY no "
                                 "longer unlocks it. Nothing else changes."])


# app.js's functions on bare elements: enough for what is checked, shown, disabled and focused
PAGE = r"""
const fs = require("fs");
const window = {};
eval(fs.readFileSync(process.argv[process.argv.length - 1], "utf8"));
const ExtrasView = window.ExtrasView;
const all = {}, sent = [], asked = [];
const el = (id, parent) => (all[id] = { id, parent, hidden: false, disabled: false, checked: false, textContent: "", title: "",
  classList: { toggle(name, on) { all[id][name] = on; } },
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
for (const id of ["pill", "extras-box", "extras-form"]) el(id, body);
for (const id of ["extras-home-text", "extras-home-warn", "extras-home-note", "extras-home-stop", "extras-open"])
  el(id, all["extras-box"]);
for (const id of ["extras-warn", "extras-run", "extras-foot"]) el(id, all["extras-form"]);
for (const id of ["extras-note", "extras-stop"]) el(id, all["extras-run"]);
for (const id of ["extras-msg", "extras-change"]) el(id, all["extras-foot"]);
for (const [part, list] of Object.entries(ExtrasView.CHOICES)) for (const [value] of list) {
  el(`x-${part}-${value}`, all["extras-form"]); el(`x-${part}-${value}-hint`, all["extras-form"]);
}
const job = (id, parent) => ({ el: el(id, parent), update(p) { this.last = p; } });
const extrasJobs = [job("job-home", all["extras-box"]), job("job-here", all["extras-run"])];
const h = (tag, attrs, ...children) => children.join("");
let answer = true, reply = { ok: true, status: 202, data: {} };
const confirmDialog = async (lines, label) => { asked.push([lines, label]); return answer; };
const api = async (path, body) => { sent.push([path, body]); return reply; };
const toast = (text) => sent.push(["toast", text]);
const poll = async () => {};
let state = null, closing = false, extrasDraft = null;
const BUSY = new Set(["applying", "building", "starting", "running", "downloading", "removing"]);
const isBusy = () => BUSY.has(state.session.status);
const show = (extras, status = "idle", update = null) => {
  state = { extras, session: { status, message: "", progress: null }, update_all: update };
  renderExtras();
};
const chosen = () => Object.entries(ExtrasView.CHOICES).map(([part, list]) =>
  list.filter(([value]) => $(`x-${part}-${value}`).checked).map(([value]) => value));
const idle = { equipment: "game", diamond_dynasty: false, cannot: null, unlocks_at_play: false, failed: null, running: false, stopping: false };
const out = [];
"""
FUNCTIONS = ("renderExtras", "drawExtras", "keepExtrasFocus", "chooseExtra", "changeExtras", "stopExtras")


@unittest.skipUnless(shutil.which("node"), "Node is not installed")
class PageTests(unittest.TestCase):
    def page(self, script: str) -> list:
        app = (WEB / "app.js").read_text(encoding="utf-8")
        found = [re.search(rf"^(?:async )?function {name}\(.*?^}}$", app, re.S | re.M) for name in FUNCTIONS]
        self.assertTrue(all(found), "app.js has no " + ", ".join(n for n, m in zip(FUNCTIONS, found) if not m))
        code = PAGE + "\n".join(m.group(0) for m in found) + "\n(async () => {\n" + script + "\nconsole.log(JSON.stringify(out)); })();"
        return node(code, str(WEB / "extrasview.js"))

    def test_a_choice_that_is_not_applied_survives_the_polls(self):
        self.assertEqual(self.page("""
            show(idle); out.push(chosen(), $("extras-change").disabled);
            chooseExtra("equipment", "owned"); out.push(chosen(), $("extras-change").disabled);
            show({ ...idle }); out.push(chosen(), $("extras-change").disabled);
            chooseExtra("equipment", "game"); out.push($("extras-change").disabled);
            show({ ...idle, equipment: "packs" }); out.push(chosen(), $("extras-change").disabled);"""), [
            [["game"], [False]], True, [["owned"], [False]], False, [["owned"], [False]], False,
            True, [["packs"], [False]], True])   # back on what the game has: a change made in Fastball's window shows

    def test_the_games_own_equipment_is_greyed_out_with_its_reason(self):
        out = self.page("""
            const game = () => [$("x-equipment-game").disabled, $("x-equipment-game-hint").textContent];
            show(idle); out.push(game());
            chooseExtra("diamond_dynasty", true); out.push(chosen(), game(), $("extras-msg").textContent);
            chooseExtra("diamond_dynasty", false); out.push(chosen(), game(), $("extras-msg").textContent);""")
        self.assertEqual((out[0][0], out[1], out[2][0], out[4], out[5]), (False, [["packs"], [True]], True,
                                                                          [["game"], [False]], out[0]))
        self.assertIn("Diamond Dynasty", out[2][1])
        self.assertIn("Earn it from packs", out[3])
        self.assertEqual(out[6], "")

    def test_while_it_runs(self):
        out = self.page("""
            const parts = () => ["extras-box", "job-home", "job-here", "extras-stop", "extras-home-stop", "extras-change",
              "extras-open"].filter((id) => !$(id).closest("[hidden]"));
            show(idle); out.push(parts());
            chooseExtra("diamond_dynasty", true);
            show({ ...idle, running: true }, "downloading");
            out.push(parts(), chosen(), $("x-diamond_dynasty-true").disabled, $("extras-stop").disabled);
            show({ ...idle, running: true, stopping: true }, "downloading");
            out.push([$("extras-stop").disabled, $("extras-home-stop").textContent, $("extras-note").textContent]);
            show({ ...idle, failed: "Why." }, "error");
            out.push(parts(), chosen(), [$("extras-home-warn").textContent, $("extras-warn").textContent]);
            show({ ...idle, equipment: "packs", diamond_dynasty: true }); out.push(parts(), chosen(), $("extras-change").disabled);""")
        self.assertEqual(out[0], ["extras-change"])
        self.assertEqual(out[1], ["extras-box", "job-home", "job-here", "extras-stop", "extras-home-stop"])
        self.assertEqual(out[2:5], [[["packs"], [True]], True, False])
        self.assertEqual(out[5], [True, "STOPPING …", "Stopping as soon as this can be left; what is downloaded is kept."])
        self.assertEqual(out[6:9], [["extras-box", "extras-change", "extras-open"], [["packs"], [True]], ["Why.", "Why."]])
        self.assertEqual(out[9:], [["extras-change"], [["packs"], [True]], True])

    def test_only_the_running_job_shows_on_home(self):
        self.assertEqual(self.page("""
            show({ ...idle, failed: "Why." }, "error", { running: false }); out.push($("extras-box").hidden);
            show({ ...idle, failed: "Why." }, "building", { running: true }); out.push($("extras-box").hidden);"""),
            [False, True])
        app = (WEB / "app.js").read_text(encoding="utf-8")
        self.assertIn('$("update-box").hidden = !(u || backHere) || !!(state.extras && state.extras.running);', app)

    def test_what_is_in_the_way(self):
        self.assertEqual(self.page("""
            show({ ...idle, equipment: "owned", cannot: "Because." });
            out.push(chosen(), $("x-equipment-packs").disabled, $("extras-change").disabled, $("extras-warn").textContent);
            show(idle); chooseExtra("equipment", "owned"); show(idle, "building");
            out.push($("extras-change").disabled, $("x-equipment-packs").disabled);"""),
            [[["owned"], [False]], True, True, "Because.", True, False])

    def test_change_asks_first_and_sends_the_choice(self):
        out = self.page("""
            show(idle); await changeExtras(); out.push([asked.length, sent.length]);
            chooseExtra("equipment", "owned"); answer = false; await changeExtras(); out.push([asked.length, sent.length]);
            answer = true; await changeExtras(); out.push(sent.splice(0), asked[1][1]);
            reply = { ok: false, status: 409, data: { error: "No." } }; await changeExtras(); out.push(sent.splice(0)[1]);
            reply = { ok: true, status: 200, data: {} }; await stopExtras(); out.push(sent.splice(0));""")
        self.assertEqual(out, [[0, 0], [1, 0], [["/api/extras", {"equipment": "owned", "diamond_dynasty": False}]], "CHANGE",
                               ["toast", "No."], [["/api/extras/stop", {}]]])

    def test_the_focus_never_falls_off_the_page_and_no_poll_takes_it(self):
        self.assertEqual(self.page("""
            const from = (id, ...args) => { $(id).focus(); show(...args); out.push(document.activeElement.id); };
            const run = { ...idle, running: true };
            show(idle); from("x-equipment-owned", idle);
            show(idle); from("pill", run, "downloading");
            show(idle); from("extras-change", run, "downloading");
            show(idle); from("x-equipment-owned", run, "downloading");
            show(run, "downloading"); from("extras-home-stop", run, "downloading");
            show(run, "downloading"); from("extras-home-stop", { ...run, stopping: true }, "downloading");
            show(run, "downloading"); from("extras-home-stop", idle);
            show(run, "downloading"); from("extras-stop", idle);
            show({ ...idle, failed: "Why." }, "error"); from("extras-open", idle);"""),
            ["x-equipment-owned", "pill", "extras-form", "extras-form", "extras-home-stop", "extras-box", "pill",
             "extras-form", "pill"])


class WiringTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = (WEB / "app.js").read_text(encoding="utf-8")
        cls.page = (WEB / "index.html").read_text(encoding="utf-8")

    def test_the_page_loads_it_before_app_js(self):
        self.assertLess(self.page.index('src="extrasview.js"'), self.page.index('src="app.js"'))

    def test_every_element_is_there_once(self):
        for name in re.findall(r'\$\("(extras-[a-z-]+)"\)', self.app):
            self.assertEqual(self.page.count(f'id="{name}"'), 1, name)

    def test_the_arrow_keys_pass_a_choice_that_is_greyed_out(self):
        self.assertIn("a.pill, input:not(:disabled), pre.log", self.app)

    def test_putting_the_game_back_says_that_the_choice_stays(self):
        self.assertIn("What you chose in SETTINGS > OFFLINE EXTRAS stays in the game.", self.app)

    def test_the_old_note_is_gone(self):
        self.assertNotIn("its launcher window", " ".join(self.page.split()))
        self.assertIn("SETTINGS, under OFFLINE EXTRAS", " ".join(self.page.split()))


if __name__ == "__main__":
    unittest.main()
