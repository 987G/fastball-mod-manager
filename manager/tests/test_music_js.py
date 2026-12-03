"""web/music.js (the MUSIC+ tab): its plain helpers (what a role shows, the start-point sentence, nudges, the one-line
Set up, the RTTS player first) run in Node (skipped where Node is not installed); the wiring (pill after SOUNDS, the
page loads it, the hint, the routes it calls, the plain wording) is read from the files."""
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
eval(fs.readFileSync(process.argv[process.argv.length - 1], "utf8"));
const M = window.MusicPlus;
const song = (o) => Object.assign({ file: "a.mp3", title: "Hit", artist: "Band", missing: false, start: null }, o);
const out = {
  clock: [M.clock(0), M.clock(42), M.clock(42.5), M.clock(75), M.clock(null)],
  nudge: [M.nudge(10, -2), M.nudge(1, -2), M.nudge(0.1, 0.5), M.nudge(10.3, 0.5)],
  start: [M.startSentence(null), M.startSentence({ seconds: 3, by: "yours" }), M.startSentence({ seconds: 3, by: "found" }),
          M.startSentence({ seconds: 3, by: "found", how: "preview" }), M.startSentence({ seconds: 3, by: "found", how: "guess" })],
  sources: ["walkupdb", "pick", "none"].map((s) => M.sourceText({ source: s })).concat([M.sourceText({ source: "playlist", playlist: "Rock" })]),
  pick: M.roleView({ source: "pick", songs: [song({ start: { seconds: 12, by: "yours" } })] }, "walkup"),
  missing: M.roleView({ source: "pick", songs: [song({ missing: true })] }, "walkup"),
  skipped: M.roleView({ source: "walkupdb", songs: [song()], pick: { source: "pick", songs: [] },
                        pick_skipped: "None of this pick's songs is in the songs folder, so the game ignores it." }, "walkup"),
  entrance: M.roleView({ source: "none", songs: [] }, "entrance"),
  entranceNoted: M.roleView({ source: "none", songs: [], note: "With no entrance song he comes in to his walk-up song." }, "entrance"),
  big: M.roleView({ source: "walkupdb", songs: [song({ title: "A1", artist: "B", missing: true }), song({ title: "A2", artist: "B", missing: true }),
        song({ title: "A3", artist: "B", missing: true }), song({ title: "Have", artist: "B", file: "h.mp3" }),
        song({ title: "A4", artist: "B", missing: true }), song({ title: "A5", artist: "B", missing: true })] }, "walkup"),
  noWalkup: M.roleView(null, "walkup"),
  line: [M.setupLine({ installed: true, counts: { walkupdb: 5, songs: 2 } }),
         M.setupLine({ installed: true, counts: { walkupdb: 5, songs: 0 } }),
         M.setupLine({ installed: true, counts: { walkupdb: 0, songs: 3 } }), M.setupLine(null)],
  made: M.madeEntries({ players: [{ last: "Roe", jersey: 4, bats: "L", rtts: false }] }).map((p) => M.madeName(p)),
  madeTwo: M.madeEntries({ players: [{ last: "Roe", jersey: 4, bats: "L" }, { last: "Me", jersey: 1, bats: "R", rtts: true }] }).map((p) => M.madeName(p)),
  none: M.madeEntries(null).length,
  body: [M.madeBody({ rtts: true }, "walkup", null), M.madeBody({ rtts: false, last: "Roe", jersey: 4, bats: "L" }, "entrance", { songs: ["a.mp3"] })],
  fallback: M.ENTRANCE_FALLBACK, next: M.NEXT_GAME, helper: M.HELPER_SENTENCE,
  pill: [M.pillShown(true, null), M.pillShown(false, null), M.pillShown(false, { can_restore: false }),
         M.pillShown(false, { can_restore: true }), M.pillShown(true, { can_restore: false })],
  pickBody: M.pickBody({ i: 3, id: 10, last: "Betts", first: "Mookie" }, "walkup", null),
  playlistBody: [M.playlistBody("Rock", ["a.mp3"], true), M.playlistBody("Rock", ["a.mp3"], false)],
  itunes: M.ITUNES_SENTENCE,
  maybe: M.madeEntries({ players: [{ last: "Roe", jersey: 4, bats: "L", maybe_rtts: true }] }).map((p) => M.madeName(p)),
};
const S = (o) => Object.assign({ installed: true, on: true, counts: { walkupdb: 0, songs: 0, no_start: 0 } }, o);
const ids = (x) => M.setupSteps(x).map((t) => t.id + (t.done ? "+" : "-") + (t.next ? "*" : ""));
const NOW = Date.UTC(2026, 11, 2, 12, 0, 0);
out.steps = [ids(S({})), ids(S({ on: false })), ids(S({ counts: { walkupdb: 5, songs: 0, no_start: 0 } })),
  ids(S({ counts: { walkupdb: 5, songs: 3, no_start: 2 } })), ids(S({ counts: { walkupdb: 5, songs: 3, no_start: 0 } })),
  M.setupSteps(null)];
// stepStatus reads the real clock, so the list is stamped with the real time (a fixed date only passed on that day)
out.status = [M.stepStatus("list", S({ counts: { walkupdb: 3310, songs: 0 }, walkupdb_updated: Date.now() / 1000 })),
  M.stepStatus("list", S({})), M.stepStatus("songs", S({ counts: { songs: 1 } })), M.stepStatus("starts", S({ counts: { songs: 4, no_start: 1 } })),
  M.stepStatus("starts", S({ counts: { songs: 4, no_start: 0 } }))];
out.ago = [M.ago(NOW / 1000 - 60, NOW), M.ago(NOW / 1000 - 86400, NOW), M.ago(NOW / 1000 - 3 * 86400, NOW), M.ago(null, NOW)];
const many = Array.from({ length: 12 }, (_, i) => ({ title: "t" + i }));
out.shown = [M.missingShown(many, false), M.missingShown(many, true), M.missingShown(many.slice(0, 4), false), M.missingShown(null, false)]
  .map((v) => [v.rows.length, v.hidden]);
out.intro = M.SETUP_INTRO;
out.noStart = [M.noStart([{ start: null }, { start: { seconds: 1 } }, {}]), M.noStart([]), M.noStart(null)];
(async () => {
  // a job that runs, runs, then is done: the reload runs once, after the done state, and sees the final state
  const seq = [{ running: true }, { running: true }, { running: false }];
  const log = [];
  let i = 0;
  const job = await M.runJobPoll(async () => ({ ok: true, data: { job: seq[Math.min(i++, 2)] } }), async () => {},
    (d) => log.push("state:" + d.job.running), async (j) => { log.push("reload:" + (j && j.running)); });
  out.poll = { log, polls: i, last: job.running };
  // a drawing error and a run of failed polls must still end in the reload
  const log2 = [];
  await M.runJobPoll(async () => ({ ok: true, data: { job: { running: false } } }), async () => {},
    () => { throw new Error("draw"); }, async () => { log2.push("reload"); });
  await M.runJobPoll(async () => ({ ok: false, data: {} }), async () => {}, () => {}, async () => { log2.push("reload-bad"); }, 3);
  out.poll2 = log2;
  console.log(JSON.stringify(out));
})();
"""


class MusicHelpersTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not shutil.which("node"):
            raise unittest.SkipTest("Node is not installed")
        run = subprocess.run(["node", "-e", HARNESS, "--", str(WEB / "music.js")], capture_output=True, text=True, encoding="utf-8", timeout=60)
        assert run.returncode == 0, run.stderr
        cls.out = json.loads(run.stdout)

    def test_clock_and_nudges(self):
        self.assertEqual(self.out["clock"], ["0:00", "0:42", "0:42.5", "1:15", ""])
        self.assertEqual(self.out["nudge"], [8, 0, 0.6, 10.8])      # never before the start of the song

    def test_start_sentence(self):
        s = self.out["start"]
        self.assertIn("No start point yet", s[0])
        self.assertIn("yourself", s[1])
        self.assertIn("found this start by itself", s[2])
        self.assertIn("store's preview", s[3])
        self.assertIn("guessed", s[4])
        self.assertEqual(len(set(s)), 5)

    def test_role_views(self):
        self.assertEqual(self.out["sources"], ["From walkupdb", "Your pick", "No song", "Playlist “Rock”"])
        pick = self.out["pick"]
        self.assertEqual((pick["source"], pick["songs"][0]["text"], pick["songs"][0]["note"], pick["clearable"]),
                         ("Your pick", "Hit - Band", "starts at 0:12", True))
        miss = self.out["missing"]["songs"][0]
        self.assertTrue(miss["missing"])
        self.assertEqual(miss["note"], "")                      # all missing: said once for the row
        self.assertEqual(self.out["missing"]["missingNote"], "none of these are in your songs folder yet")
        big = self.out["big"]
        self.assertEqual([s["text"] for s in big["songs"]], ["Have - B", "A1 - B", "A2 - B"])   # files first, three at most
        self.assertEqual((big["more"], len(big["all"]), big["missingNote"]), (3, 6, ""))
        self.assertEqual(big["all"][3]["note"], "no file in the songs folder")                 # a mixed row keeps its marks
        skipped = self.out["skipped"]
        self.assertTrue(skipped["clearable"])               # the skipped pick can still be cleared
        self.assertIn("ignores it", skipped["notes"][0])
        # the entrance fallback is said once per section (ENTRANCE_FALLBACK), not on every pitcher
        self.assertEqual(self.out["entrance"]["notes"], [])
        self.assertEqual(self.out["entranceNoted"]["notes"], [])
        self.assertEqual((self.out["noWalkup"]["source"], self.out["noWalkup"]["notes"]), ("No song", []))
        self.assertEqual(self.out["fallback"], "With no entrance song, a pitcher comes in to his walk-up song.")

    def test_set_up_collapses_only_when_done(self):
        line = self.out["line"]
        self.assertEqual(line[0], "Set up is done: 5 players from walkupdb and 2 songs in your folder.")
        self.assertEqual(line[1:], [None, None, None])

    def test_set_up_is_a_checklist_with_one_next_step(self):
        a, off, no_songs, no_starts, all_done, none = self.out["steps"]
        self.assertEqual(a, ["list-*", "songs-", "starts-"])
        self.assertEqual(off, ["on-*", "list-", "songs-", "starts-"])         # step 0 only while Music+ is off
        self.assertEqual(no_songs, ["list+", "songs-*", "starts-"])
        self.assertEqual(no_starts, ["list+", "songs+", "starts-*"])
        self.assertEqual(all_done, ["list+", "songs+", "starts+"])             # nothing left to highlight
        self.assertEqual(none, [])

    def test_step_status_lines(self):
        s = self.out["status"]
        self.assertEqual(s[0], "Done: 3,310 players, updated today.")
        self.assertEqual(s[1], "Not done yet: there is no list of walk-up songs.")
        self.assertEqual(s[2], "Done: Music+ sees 1 song in the folder.")
        self.assertEqual(s[3], "1 song has no start point yet.")
        self.assertEqual(s[4], "Done: every song has a start point.")
        self.assertEqual(self.out["ago"], ["today", "yesterday", "3 days ago", ""])

    def test_missing_list_shows_five_then_all(self):
        self.assertEqual(self.out["shown"], [[5, 7], [12, 0], [4, 0], [0, 0]])

    def test_songs_without_a_start_come_from_the_fresh_scan(self):
        self.assertEqual(self.out["noStart"], [2, 0, 0])
        fix = self.js_text().split("function fixCount")[1].split("const fail")[0]
        self.assertIn("counts.songs = st.songs.songs.length", fix)
        self.assertIn("counts.no_start = noStart(st.songs.songs)", fix)     # step 3 is not "done" off the stale index

    def js_text(self):
        return (WEB / "music.js").read_text(encoding="utf-8")

    def test_intro_is_one_plain_sentence(self):
        self.assertEqual(self.out["intro"], "Do these steps once, in order; after that you only come back here to update.")

    def test_the_end_of_a_job_reloads_everything(self):
        self.assertEqual(self.out["poll"], {"log": ["state:true", "state:true", "state:false", "reload:false"], "polls": 3, "last": False})
        # the reload comes after the poll saw running: false (it is called with that last job) ...
        self.assertEqual(self.out["poll2"], ["reload", "reload-bad"])           # ... and even after a drawing error or dead polls

    def test_rtts_player_always_first(self):
        self.assertEqual(self.out["made"], ["Your Road to the Show player", "Roe  #4"])
        self.assertEqual(self.out["madeTwo"], ["Your Road to the Show player", "Roe  #4"])   # one entry, never two
        self.assertEqual(self.out["none"], 1)
        self.assertEqual(self.out["body"][0]["rtts"], True)
        self.assertEqual(self.out["body"][1], {"rtts": False, "last": "Roe", "jersey": 4, "bats": "L", "role": "entrance",
                                               "value": {"songs": ["a.mp3"]}})

    def test_pill_also_shows_when_music_plus_can_be_put_back(self):
        self.assertEqual(self.out["pill"], [True, False, False, True, True])

    def test_pick_names_its_player_and_a_new_playlist_says_so(self):
        self.assertEqual(self.out["pickBody"], {"i": 3, "id": 10, "last": "Betts", "role": "walkup", "value": None})
        self.assertEqual(self.out["playlistBody"], [{"name": "Rock", "files": ["a.mp3"], "new": True},
                                                    {"name": "Rock", "files": ["a.mp3"]}])
        self.assertIn("playlistBody(next, st.sel, isNew)", (WEB / "music.js").read_text(encoding="utf-8"))

    def test_a_created_player_that_may_be_the_rtts_player_says_so(self):
        self.assertEqual(self.out["maybe"], ["Your Road to the Show player",
                                             "Roe  #4  (also your Road to the Show player?)"])

    def test_find_start_points_says_it_asks_itunes(self):
        line = "asks Apple's iTunes store for a short preview of each song to line it up"
        self.assertIn(line, self.out["itunes"])
        self.assertIn("nothing is kept", self.out["itunes"])
        dev = WEB.parent / "docs" / "public" / "README.md"   # the public repository has it at its root
        readme = (dev if dev.is_file() else WEB.parent.parent / "README.md").read_text(encoding="utf-8")
        self.assertIn(line, readme)
        self.assertIn("installed but switched off", readme)
        self.assertIn("PUT MUSIC+ BACK", readme)
        self.assertNotIn("stays removed", readme)

    def test_sentences(self):
        self.assertEqual(self.out["next"], "Changes play from the next game you start.")
        self.assertEqual(self.out["helper"], "The start-point helper is not built yet.")


class MusicWiringTest(unittest.TestCase):
    def setUp(self):
        self.js = (WEB / "music.js").read_text(encoding="utf-8")

    def test_page_loads_music_after_sounds(self):
        page = (WEB / "index.html").read_text(encoding="utf-8")
        self.assertIn('<link rel="stylesheet" href="music.css"><script src="music.js" defer></script>', page)
        self.assertLess(page.index("sounds.js"), page.index("music.js"))
        self.assertTrue((WEB / "music.css").is_file())

    def test_pill_after_sounds_and_only_when_listed(self):
        self.assertIn("sounds.after(pill)", self.js)
        self.assertIn('"walkup-music"', self.js)
        self.assertIn("(state.mods || []).some", self.js)
        self.assertIn("pill.hidden = !pillShown(on, restorable)", self.js)       # PUT MUSIC+ BACK stays reachable
        self.assertIn('hidden: true }, "MUSIC+")', self.js)
        self.assertIn('SCREENS.push("music")', self.js)

    def test_hint_for_the_screen(self):
        app = (WEB / "app.js").read_text(encoding="utf-8")
        self.assertRegex(app, r'SCREEN_HINTS = \{[^}]*\n  music: "[^"]+\."')

    def test_find_box_is_kept_and_not_trimmed(self):
        self.assertNotIn("value.trim()", self.js.split("const finder")[1].split("function drawCards")[0])
        self.assertIn("st.filter.trim().toLowerCase()", self.js)          # trimmed only when filtering
        self.assertIn("const cardsBox", self.js)                            # only the cards are redrawn

    def test_song_count_comes_from_the_scan_and_jobs_always_report(self):
        self.assertIn("st.setup.counts.songs = st.songs.songs.length", self.js)
        self.assertIn("if (++bad >= (maxBad || 5)) break;", self.js)                    # a failed poll is retried
        self.assertIn("const mine = ++playToken", self.js)                  # only the newest start plays

    def test_look_again_redraws_the_panel(self):
        self.assertIn("await loadSongs(); redraw();", self.js)
        self.assertIn("pause", self.js.split("function showSide")[1].split("}")[0])

    def test_end_of_job_reloads_state_songs_missing_and_the_open_tab(self):
        reload = self.js.split("async function reloadAfterJob")[1].split(chr(10) + "  }" + chr(10))[0]
        for call in ("loadState()", "loadSongs()", "loadMissing()", "loadTab()"):
            self.assertIn(call, reload)
        self.assertIn('runJobPoll(() => get("state"), sleep, ', self.js)
        self.assertIn("finally {" + chr(10) + "      st.polling = false;", self.js)        # a slip never leaves the poll locked

    def test_the_poll_lock_is_released_in_one_place_and_a_busy_start_joins_the_poll(self):
        self.assertEqual(self.js.count("st.polling = false"), 1)
        self.assertIn("st.polling = false;                  // the one place the lock is released", self.js)
        start = self.js.split("async function startJob")[1].split("switchOn")[0]
        self.assertIn('r.status === 409 && /already running/.test(r.data.error || "")', start)
        self.assertIn("pollJob(); return;", start)

    def test_set_up_rows_have_button_status_and_progress_together(self):
        for text in ("Press ${label} to download which song each player walks up to, from ", "GET THE LIST", "UPDATE THE LIST",
                     "Press SWITCH ON MUSIC+", "Press FIND START POINTS", "then press LOOK AGAIN", "mp-step-sub", "progressBox(job)",
                     "show all ${m.songs.length}"):
            self.assertIn(text, self.js)
        self.assertNotIn("DOWNLOAD THE LIST", self.js)
        self.assertNotIn("Do this once", self.js)

    def test_every_request_is_a_music_route(self):
        routes = set(re.findall(r'\b(?:get|post)\("([a-z-]+)"', self.js)) | set(re.findall(r'startJob\("([a-z-]+)"', self.js))
        self.assertEqual(routes, {"state", "missing", "teams", "team", "made", "pick", "songs", "playlists", "playlist",
                                  "start", "open-songs", "sync", "find-starts", "switch-on", "bring-back"})

    def test_plain_wording_and_sentences(self):
        for jargon in ("lookup.tsv", "spotify id", ".tsv", "walkupdb.json", "starts.json"):
            self.assertNotIn(jargon, self.js)
        self.assertIn("Changes play from the next game you start.", self.js)
        self.assertIn("The start-point helper is not built yet.", self.js)
        self.assertIn('"Entrance song"', self.js)


if __name__ == "__main__":
    unittest.main()
