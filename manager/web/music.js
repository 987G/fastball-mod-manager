"use strict";
/* MUSIC+ screen: who walks up to what song. Teams (each player's songs, set / playlist / clear), Your player (the
 * Road to the Show player first, then created players), Playlists, and Set up (walkupdb list, songs folder, missing
 * songs, start points). Any song row opens the start-point editor in the side panel. Loaded after app.js (defer);
 * adds its own pill (shown only when the mod is listed in /api/state) and screen, and uses app.js's helpers (h, $,
 * api, toast, confirmDialog, SCREENS, route, state). Every request goes to /api/music/ (app/musicapi.py).
 * The plain helpers at the top are also exported as window.MusicPlus (tests/test_music_js.py runs them in Node). */
(() => {
  const MOD_ID = "walkup-music";
  const MAX_SONGS = 3;              // songs shown on one row; the rest open in the side panel
  const NEXT_GAME = "Changes play from the next game you start.";
  const HELPER_SENTENCE = "The start-point helper is not built yet.";
  const NUDGES = [-2, -0.5, 0.5, 2];
  const ENTRANCE_FALLBACK = "With no entrance song, a pitcher comes in to his walk-up song.";
  const RTTS_NAME = "Your Road to the Show player";
  const MAYBE_RTTS = "(also your Road to the Show player?)";
  const SETUP_INTRO = "Do these steps once, in order; after that you only come back here to update.";
  const ITUNES_SENTENCE = "Finding start points asks Apple's iTunes store for a short preview of each song to line it up, and nothing is kept.";

  // ---- plain helpers (no page needed) -----------------------------------------------------------------------------
  const clock = (s) => {
    if (s === null || s === undefined || !isFinite(s)) return "";
    const m = Math.floor(s / 60), r = s - m * 60;
    return `${m}:${(r < 10 ? "0" : "") + (Math.round(r * 10) / 10).toFixed(r % 1 ? 1 : 0)}`;
  };
  const nudge = (value, by) => Math.max(0, Math.round((+value + by) * 10) / 10);
  const signed = (n) => (n > 0 ? "+" : "-") + Math.abs(n);

  /** One sentence on how a song's start was found. start = {seconds, by, how?} or null. */
  function startSentence(start) {
    if (!start) return "No start point yet, so this song plays from its beginning.";
    if (start.by === "yours") return "You set this start yourself.";
    if (start.how === "preview") return "Music+ matched this start to the store's preview of the song.";
    if (start.how === "guess") return "Music+ guessed this start; play it and nudge it if it is off.";
    return "Music+ found this start by itself; play it and nudge it if it is off.";
  }
  const startLabel = (start) => (start ? "starts at " + clock(start.seconds) : "no start point yet");

  function sourceText(role) {
    if (!role) return "No song";
    if (role.source === "walkupdb") return "From walkupdb";
    if (role.source === "pick") return "Your pick";
    if (role.source === "playlist") return `Playlist “${role.playlist}”`;
    return "No song";
  }
  const songText = (s) => (s.artist ? `${s.title} - ${s.artist}` : s.title || s.file || "Unknown song");

  /** What a role (walk-up or entrance) shows: where the songs come from, each song, the notes. */
  function roleView(role, kind) {
    const r = role || { source: "none", songs: [] };
    const all = (r.songs || []).map((s) => ({ file: s.file, text: songText(s), missing: !!s.missing, start: s.start || null }));
    all.sort((a, b) => a.missing - b.missing);                      // songs with a file first (the sort keeps the order)
    const allMissing = all.length > 0 && all.every((s) => s.missing);
    for (const s of all) s.note = s.missing ? (allMissing ? "" : "no file in the songs folder") : startLabel(s.start);
    const out = { source: sourceText(r), songs: all.slice(0, MAX_SONGS), all, more: Math.max(0, all.length - MAX_SONGS),
      allMissing, missingNote: allMissing ? "none of these are in your songs folder yet" : "",
      notes: [], clearable: r.source === "pick" || r.source === "playlist" || !!r.pick };
    if (r.pick_skipped) out.notes.push(r.pick_skipped);
    return out;
  }

  /** The one line Set up shrinks to, or null while it still needs doing. */
  function setupLine(s) {
    if (!s || !s.installed || !s.counts) return null;
    if (!(s.counts.walkupdb > 0 && s.counts.songs > 0)) return null;
    return `Set up is done: ${s.counts.walkupdb} players from walkupdb and ${s.counts.songs} songs in your folder.`;
  }

  const SHOWN_MISSING = 5;
  /** How many of the scanned songs have no start point (the scan is fresher than the state's tag index). */
  const noStart = (list) => (list || []).filter((x) => !x.start).length;
  const plural = (n, one, many) => `${n.toLocaleString("en-US")} ${n === 1 ? one : many}`;

  /** "today", "yesterday", "3 days ago" for the epoch seconds the list was written (empty when unknown). */
  function ago(epoch, nowMs) {
    if (!epoch) return "";
    const day = (ms) => Math.floor((ms - new Date(ms).getTimezoneOffset() * 60000) / 86400000);
    const d = day(nowMs === undefined ? Date.now() : nowMs) - day(epoch * 1000);
    return d <= 0 ? "today" : d === 1 ? "yesterday" : `${d} days ago`;
  }

  /** The checklist: which steps show, which are done, and which one is NEXT (the first not done, the one that gets
   *  the highlighted button). Step 0 (switch on) shows only while Music+ is off. */
  function setupSteps(s) {
    if (!s || !s.installed || !s.counts) return [];
    const c = s.counts;
    const steps = [];
    if (s.on === false) steps.push({ id: "on", done: false });
    steps.push({ id: "list", done: c.walkupdb > 0 });
    steps.push({ id: "songs", done: c.songs > 0 });
    steps.push({ id: "starts", done: c.songs > 0 && c.no_start === 0 });
    const next = steps.find((x) => !x.done);
    for (const x of steps) x.next = x === next;
    return steps;
  }

  /** The "Done: ..." line of a finished step, else the line that says what is left. */
  function stepStatus(id, s) {
    const c = s.counts;
    if (id === "on") return "Music+ is off, so the game plays no songs yet.";
    if (id === "list") return c.walkupdb > 0
      ? `Done: ${plural(c.walkupdb, "player", "players")}${s.walkupdb_updated ? ", updated " + ago(s.walkupdb_updated) : ""}.`
      : "Not done yet: there is no list of walk-up songs.";
    if (id === "songs") return c.songs > 0
      ? `Done: Music+ sees ${plural(c.songs, "song", "songs")} in the folder.`
      : "Not done yet: Music+ sees no songs in the folder.";
    if (c.songs > 0 && c.no_start === 0) return "Done: every song has a start point.";
    return c.songs > 0 ? `${plural(c.no_start || 0, "song has", "songs have")} no start point yet.`
      : "Nothing to do until there are songs in the folder.";
  }

  /** The first lines of the missing-songs list, or all of them once the player asked. */
  function missingShown(list, all) {
    const rows = list || [];
    return { rows: all ? rows : rows.slice(0, SHOWN_MISSING), hidden: all ? 0 : Math.max(0, rows.length - SHOWN_MISSING) };
  }

  /** Follows a job until it is not running, then reloads everything it can have changed. get() -> {ok, data};
   *  onState(data) draws; reload(job) runs once at the end, however the loop ended. Returns the last job. */
  async function runJobPoll(get, sleep, onState, reload, maxBad) {
    let job = null, bad = 0;
    try {
      for (;;) {                                // asks at least once, so a job that is already done still reports
        await sleep(800);
        const r = await get();
        if (!r.ok) { if (++bad >= (maxBad || 5)) break; continue; }
        bad = 0;
        job = r.data.job;
        try { onState(r.data); } catch (e) { /* a drawing slip must not stop the poll */ }
        if (!job || !job.running) break;
      }
    } finally {
      await reload(job);
    }
    return job;
  }

  /** RTTS player first (one entry, made up when the list has none), then the created players as the list gives them. */
  function madeEntries(data) {
    const rows = (data && data.players) || [];
    const none = { source: "none", songs: [] };
    const rtts = rows.find((p) => p.rtts) || { rtts: true, walkup: none, entrance: none };
    return [Object.assign({}, rtts, { rtts: true })].concat(rows.filter((p) => !p.rtts));
  }
  const madeName = (p) => (p.rtts ? RTTS_NAME
    : `${p.last}${p.jersey !== undefined && p.jersey !== null ? "  #" + p.jersey : ""}${p.maybe_rtts ? "  " + MAYBE_RTTS : ""}`);
  const madeBody = (p, role, value) => (p.rtts ? { rtts: true, last: "", jersey: 0, bats: "R", role, value }
    : { rtts: false, last: p.last, jersey: p.jersey, bats: p.bats, role, value });

  /** The MUSIC+ pill: while the mod is in the list, and also after it was removed, so PUT MUSIC+ BACK can be reached. */
  const pillShown = (listed, musicState) => !!listed || !!(musicState && musicState.can_restore);
  /** A pick names its player as the tab saw him; the server refuses it when that spot now holds someone else. */
  const pickBody = (p, role, value) => ({ i: p.i, id: p.id, last: p.last, role, value });
  /** Saving a playlist: a new one says so, so it never replaces one that already has its name. */
  const playlistBody = (name, files, isNew) => (isNew ? { name, files, new: true } : { name, files });

  window.MusicPlus = { clock, pillShown, pickBody, playlistBody, MAYBE_RTTS, ITUNES_SENTENCE, SETUP_INTRO, nudge, startSentence, startLabel, sourceText, roleView, setupLine, setupSteps, stepStatus, noStart, ago, missingShown, runJobPoll, madeEntries, madeName,
    madeBody, ENTRANCE_FALLBACK, NEXT_GAME, HELPER_SENTENCE, NUDGES };
  if (typeof document === "undefined" || typeof h === "undefined") return;

  // ---- page: pill, screen -----------------------------------------------------------------------------------------
  const M = "/api/music/";
  const get = (path, query) => api(M + path + (query ? "?" + new URLSearchParams(query) : ""));
  const post = (path, body) => api(M + path, body || {});
  const put = (el, ...kids) => el.replaceChildren(...kids.flat(Infinity).filter((k) => k !== null && k !== undefined && k !== false));
  const btn = (label, cls, onclick, title, disabled) => h("button", { class: "btn small " + (cls || "ghost"), type: "button",
    onclick, title: title || null, disabled: disabled || null }, label);
  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
  const fileUrl = (name) => M + "file?" + new URLSearchParams({ name });

  const pill = h("a", { class: "pill", href: "#music", "data-screen": "music", hidden: true }, "MUSIC+");
  const sounds = document.querySelector('#nav [data-screen="sounds"]');
  const builds = document.querySelector('#nav [data-screen="builds"]');
  if (sounds) sounds.after(pill); else builds.before(pill);
  SCREENS.push("music");
  const screen = h("section", { class: "screen create", id: "screen-music", hidden: true });
  $("main").append(screen);
  const listed = () => typeof state !== "undefined" && !!state && (state.mods || []).some((m) => m.id === MOD_ID);
  let restorable = null, askedAt = 0;     // /api/music/state while the mod is not listed: can it be put back?
  const showPill = () => {
    const on = listed();
    if (!on && Date.now() - askedAt > 15000) {
      askedAt = Date.now();
      get("state").then((r) => { restorable = r.ok ? r.data : null; pill.hidden = !pillShown(listed(), restorable); });
    }
    pill.hidden = !pillShown(on, restorable);
  };
  showPill();
  setInterval(showPill, 1500);

  const st = { tab: "teams", setup: null, setupOpen: false, missing: null, teams: null, skipped: [], team: null, teamData: null,
    filter: "", made: null, songs: null, playlists: null, side: null, edit: null, sel: [], seq: 0, polling: false,
    helperNote: "" };
  const tabs = h("div", { class: "pick-tabs cr-tabs", role: "tablist" });
  const err = h("div", { class: "state-error", hidden: true });
  const setupBox = h("div", { class: "mp-setup" });
  const body = h("div", { class: "mp-body" });
  const side = h("aside", { class: "cr-side mp-side", hidden: true });
  const audio = h("audio", { class: "mp-audio", controls: true, preload: "none" });
  const layout = h("div", { class: "cr-layout mp-layout nosid" },
    h("section", { class: "panel cr-panel mp-main" },
      h("div", { class: "panel-head" }, h("h2", { class: "panel-h" }, "MUSIC+")),
      h("p", { class: "lib-hint" }, "Home batters walk up, and home relievers come in, to songs from MP3 files you put in the songs folder."),
      h("p", { class: "panel-note cr-pad mp-next" }, NEXT_GAME),
      setupBox, err, tabs, body),
    side);
  screen.append(layout, audio);

  const TABS = [["teams", "TEAMS", "Pick a team to see and change the songs of its players."],
    ["made", "YOUR PLAYER", "Your Road to the Show player and the players you created."],
    ["lists", "PLAYLISTS", "Groups of songs a player can draw from."]];
  function renderTabs() {
    put(tabs, TABS.map(([id, label, tip]) => h("button", { class: "pill small" + (st.tab === id ? " active" : ""), type: "button",
      role: "tab", title: tip, onclick: () => { st.tab = id; st.team = null; closeSide(); renderTabs(); loadTab(); } }, label)));
  }
  /** The song count is what the folder holds now (the scan), not what the tag index remembered. */
  function fixCount() {
    if (st.setup && st.setup.counts && st.songs && st.songs.exists) {
      st.setup.counts.songs = st.songs.songs.length;
      st.setup.counts.no_start = noStart(st.songs.songs);
    }
  }
  const fail = (r) => { err.hidden = false; err.textContent = r.data.error || "Something went wrong."; };
  const okay = () => { err.hidden = true; };

  // ---- set up -----------------------------------------------------------------------------------------------------
  async function loadState() {
    const r = await get("state");
    if (!r.ok) { fail(r); return null; }
    st.setup = r.data;
    fixCount();
    renderSetup();
    if (r.data.job && r.data.job.running) pollJob();
    return r.data;
  }

  async function loadMissing() {
    const r = await get("missing");
    st.missing = r.ok ? r.data : null;
    renderSetup();
  }

  async function pollJob() {
    if (st.polling) return;
    st.polling = true;
    let job = null;
    try {
      job = await runJobPoll(() => get("state"), sleep, (d) => { st.setup = d; fixCount(); renderSetup(); }, reloadAfterJob);
    } finally {
      st.polling = false;                  // the one place the lock is released
    }
    if (job && job.message) toast(job.message, !!job.failed);
    if (st.setup && st.setup.job && st.setup.job.running) pollJob();     // another job began while the reload ran
  }

  /** The end of any job: read again everything it can have changed (the state, the songs, the missing list, and the
   *  team or player view that is open). Each read stands alone, so one failing does not skip the rest. */
  async function reloadAfterJob() {
    try { await loadState(); } catch (e) { /* the others still run */ }
    await Promise.allSettled([loadSongs(), loadMissing()]);
    try { await loadTab(); } catch (e) { /* the tab reports its own errors */ }
  }

  async function startJob(path) {
    const r = await post(path);
    if (!r.ok) {
      if (r.status === 409 && /already running/.test(r.data.error || "")) { toast(r.data.error); pollJob(); return; }
      if (path === "find-starts") st.helperNote = r.data.error || HELPER_SENTENCE;
      else toast(r.data.error, true);
      renderSetup();
      return;
    }
    st.helperNote = r.data.started === false ? r.data.message : "";
    if (r.data.started === false) { toast(r.data.message); renderSetup(); return; }
    if (st.setup && r.data.job) { st.setup.job = r.data.job; renderSetup(); }
    pollJob();
  }

  async function switchOn() {
    const r = await post("switch-on");
    if (!r.ok) toast(r.data.error, true);
    await loadState();
  }

  async function bringBack() {
    const r = await post("bring-back");
    if (!r.ok) toast(r.data.error, true);
    await loadState();
    await loadSongs();
    loadTab();
  }

  async function openFolder() {
    const r = await post("open-songs");
    if (!r.ok) toast(r.data.error, true);
  }

  async function refreshSongs() {
    await loadSongs();
    await loadState();
    await loadMissing();
    toast("Looked at the songs folder again.");
    loadTab();
  }

  function renderSetup() {
    const s = st.setup;
    if (!s) { put(setupBox); return; }
    if (!s.installed) {
      put(setupBox, h("div", { class: "mp-line" }, h("span", {}, "Music+ is not in your mods, so there is nothing to set here."),
        s.can_restore ? btn("PUT MUSIC+ BACK", "mint", () => bringBack(), "Puts the Music+ mod back in your mods, switched off.") : null));
      return;
    }
    const job = s.job || {};
    const line = setupLine(s);
    if (line && !st.setupOpen && !job.running) {
      put(setupBox, s.on === false ? h("ol", { class: "mp-steps" }, stepRow(setupSteps(s)[0], s, job)) : null, h("div", { class: "mp-line" }, h("span", {}, line),
        btn("SET UP", "ghost", () => { st.setupOpen = true; renderSetup(); }, "Shows the set up steps again: update the walkupdb list, open the songs folder and find start points.")));
      return;
    }
    put(setupBox,
      h("div", { class: "panel-head" }, h("h2", { class: "panel-h" }, "SET UP"),
        line ? btn("HIDE", "ghost", () => { st.setupOpen = false; renderSetup(); }, "Folds the set up steps down to one line.") : null),
      h("p", { class: "lib-hint" }, SETUP_INTRO),
      h("ol", { class: "mp-steps" }, setupSteps(s).map((step) => stepRow(step, s, job))));
  }

  /** One checklist row: the sentence and its button side by side, the status (or the progress) right under them. */
  function stepRow(step, s, job) {
    const kind = { list: "sync", starts: "find-starts" }[step.id];
    const mine = kind && job.kind === kind && (job.running || job.failed);
    const busy = !!job.running;
    const cls = (plain) => (step.next ? "mint" : plain || "ghost");
    let text, buttons, extra = null;
    if (step.id === "on") {
      text = "Press SWITCH ON MUSIC+ so the game plays your songs from the next game you start.";
      buttons = btn("SWITCH ON MUSIC+", cls(), () => switchOn(), "Switches the Music+ mod on for your next Play.");
    } else if (step.id === "list") {
      const label = s.counts.walkupdb > 0 ? "UPDATE THE LIST" : "GET THE LIST";
      text = [`Press ${label} to download which song each player walks up to, from `,
        h("a", { href: "https://walkupdb.com", target: "_blank", rel: "noopener" }, "walkupdb.com"), "."];
      buttons = btn(label, cls(), () => startJob("sync"), "Downloads the list of players and their walk-up songs from walkupdb.com.", busy);
    } else if (step.id === "songs") {
      text = "Put your MP3 files in the songs folder (OPEN SONGS FOLDER shows it), then press LOOK AGAIN.";
      buttons = h("span", { class: "mp-btns" },
        btn("OPEN SONGS FOLDER", cls(), openFolder, "Shows the songs folder in Explorer so you can drop your MP3 files in."),
        btn("LOOK AGAIN", "ghost", refreshSongs, "Reads the songs folder again after you added files."));
      extra = missingBox();
    } else {
      text = "Press FIND START POINTS to line each song up to where its music starts. " + ITUNES_SENTENCE;
      buttons = btn("FIND START POINTS", cls(), () => startJob("find-starts"),
        "Asks Apple's iTunes store for a short preview of each song without a start point to line it up; nothing is kept.", busy);
    }
    const status = mine ? progressBox(job) : h("p", { class: "mp-status" + (step.done ? " done" : "") }, stepStatus(step.id, s),
      step.id === "songs" && s.songs_folder ? [" ", h("span", { class: "mp-path" }, s.songs_folder)] : null,
      step.id === "starts" && st.helperNote ? " " + st.helperNote : null);
    return h("li", { class: "mp-step" + (step.done ? " is-done" : "") + (step.next ? " is-next" : "") },
      h("div", { class: "mp-step-row" },
        h("span", { class: "mp-mark", "aria-hidden": "true" }, step.done ? "\u2713" : ""),
        h("p", { class: "mp-step-text" }, text), buttons),
      h("div", { class: "mp-step-sub" }, status, extra));
  }

  function progressBox(job) {
    const total = job.total || 0, done = Math.min(job.done || 0, total || job.done || 0);
    return h("div", { class: "mp-job" + (job.failed ? " bad" : "") },
      h("p", { class: "field-hint" }, job.message),
      job.running && total ? h("progress", { max: total, value: done }) : null);
  }

  /** Songs walkupdb lists that have no file: the first lines, "show all N" for the rest. */
  function missingBox() {
    const m = st.missing;
    if (!m || !m.songs || !m.songs.length) return null;
    const v = missingShown(m.songs, st.missingAll);
    return h("div", { class: "mp-missing" },
      h("p", { class: "field-hint" }, `Songs walkupdb lists for your players that have no file in the songs folder (${m.total}); the most wanted first:`),
      h("ul", {}, v.rows.map((x) => h("li", {}, songText(x), `  (${plural(x.players, "player", "players")})`))),
      v.hidden || st.missingAll ? h("button", { class: "mp-more", type: "button", title: "Shows or folds the rest of this list.",
        onclick: () => { st.missingAll = !st.missingAll; renderSetup(); } },
        st.missingAll ? "show fewer" : `show all ${m.songs.length}`) : null);
  }

  // ---- songs and playlists data -----------------------------------------------------------------------------------
  async function loadSongs() {
    const r = await get("songs");
    st.songs = r.ok ? r.data : { songs: [], exists: false, message: r.data.error };
    fixCount();
    renderSetup();
  }
  async function loadPlaylists() {
    const r = await get("playlists");
    st.playlists = r.ok ? r.data.playlists : {};
  }

  // ---- player rows ------------------------------------------------------------------------------------------------
  function songLine(song) {
    const open = song.file && !song.missing ? () => openStart(song) : null;
    return h("li", { class: "mp-song" + (song.missing ? " missing" : "") },
      h("span", { class: "mp-song-name", title: song.text }, song.text), " ",
      h("span", { class: "mp-song-sub" }, song.note),
      open ? btn("START POINT", "ghost", open, "Hear this song and choose where in it the music starts.") : null);
  }

  /** One role of one player on one line: label, where it comes from, the songs, and the buttons that change it. */
  function roleLine(label, tip, role, kind, target) {
    const v = roleView(role, kind);
    return h("div", { class: "mp-rl" },
      h("span", { class: "mp-rl-label" }, label),
      h("span", { class: "mp-src" }, v.source),
      v.songs.length ? h("ul", { class: "mp-songs" }, v.songs.map(songLine)) : null,
      v.more ? h("button", { class: "mp-more", type: "button", title: "Shows all the songs of this row in the side panel.",
        onclick: () => openSongList(label, v) }, `and ${v.more} more`) : null,
      v.missingNote ? h("span", { class: "mp-song-sub mp-none" }, v.missingNote) : null,
      v.notes.map((n) => h("span", { class: "mp-song-sub" }, n)),
      h("span", { class: "mp-btns" },
        btn("CHOOSE SONGS", "ghost", () => openPicker(target, kind, label), tip),
        v.clearable ? btn("CLEAR", "ghost", () => savePick(target, kind, null),
          kind === "entrance" ? "Takes your pick away, so he comes in to his walk-up song."
            : "Takes your pick away, so he goes back to his walkupdb song if there is one.") : null));
  }

  /** The whole song list of one row in the side panel. */
  function openSongList(label, v) {
    showSide(h("h3", { class: "cr-title" }, label), h("p", { class: "cr-badge" }, v.source),
      v.missingNote ? h("p", { class: "field-hint" }, v.missingNote) : null,
      h("ul", { class: "mp-songs mp-songs-all" }, v.all.map(songLine)),
      h("div", { class: "mp-btns" }, btn("CLOSE", "ghost", closeSide, "Closes this panel.")));
  }

  const WALK_TIP = "Choose the songs he walks up to, or a playlist to draw from.";
  const ENTRANCE_TIP = "Choose the songs he comes in to when he relieves, or a playlist to draw from.";

  /** One compact row per player: name and number on the left, a line for each role on the right. */
  function playerCard(name, sub, walkup, entrance, target, withEntrance) {
    return h("div", { class: "mp-player" },
      h("div", { class: "mp-player-head" }, h("span", { class: "mp-player-name" }, name), sub ? h("span", { class: "mp-song-sub" }, sub) : null),
      h("div", { class: "mp-roles" },
        roleLine("Walk-up song", WALK_TIP, walkup, "walkup", target),
        withEntrance ? roleLine("Entrance song", ENTRANCE_TIP, entrance, "entrance", target) : null));
  }

  async function savePick(target, kind, value) {
    const r = target.made ? await post("made", madeBody(target.made, kind, value))
      : await post("pick", pickBody(target, kind, value));
    if (!r.ok) { toast(r.data.error, true); return false; }
    toast((r.data.message || "Saved.") + " " + NEXT_GAME);
    await loadTab();
    return true;
  }

  // ---- tabs: teams, your player, playlists ------------------------------------------------------------------------
  function loadTab() {
    if (st.tab === "teams") return st.team === null ? loadTeams() : loadTeam(st.team);
    if (st.tab === "made") return loadMade();
    return loadLists();
  }

  async function loadTeams() {
    const seq = ++st.seq;
    put(body, h("p", { class: "panel-note cr-pad" }, "Reading the teams …"));
    const r = await get("teams");
    if (seq !== st.seq) return;
    if (!r.ok) { fail(r); put(body); return; }
    okay();
    st.teams = r.data.teams; st.skipped = r.data.skipped || [];
    put(body,
      st.skipped.length ? h("div", { class: "mp-skipped" }, h("p", { class: "field-hint" }, "Some of your picks are not used:"),
        h("ul", {}, st.skipped.map((s) => h("li", {}, `${s.name}: ${s.reason}`)))) : null,
      h("p", { class: "lib-hint" }, "Pick a team to see its players and their songs."),
      h("div", { class: "cr-list" }, st.teams.map((t) => h("button", { class: "cr-row", type: "button",
        onclick: () => { st.team = t.t; st.filter = ""; loadTeam(t.t); } },
        h("span", { class: "cr-row-name" }, t.full || `${t.city} ${t.name}`),
        h("span", { class: "cr-row-sub" }, `${t.players} players`)))));
  }

  async function loadTeam(t) {
    const seq = ++st.seq;
    put(body, h("p", { class: "panel-note cr-pad" }, "Reading the roster …"));
    const r = await get("team", { t });
    if (seq !== st.seq) return;
    if (!r.ok) { fail(r); put(body, btn("ALL TEAMS", "ghost", backToTeams)); return; }
    okay();
    st.teamData = r.data;
    renderTeam();
  }
  function backToTeams() { st.team = null; closeSide(); loadTeams(); }

  const finder = h("input", { class: "code-search", type: "search", placeholder: "Find a player", spellcheck: "false",
    "aria-label": "Find a player", oninput: () => { st.filter = finder.value; drawCards(); } });
  const cardsBox = h("div", { class: "mp-cards" });

  /** Only the cards are rebuilt as you type, so the find box keeps its text, its spaces and its focus. */
  function drawCards() {
    const d = st.teamData;
    if (!d) return;
    const q = st.filter.trim().toLowerCase();
    const shown = (p) => !q || `${p.first} ${p.last}`.toLowerCase().includes(q);
    const card = (p, pitcher) => playerCard(`${p.first} ${p.last}`, `${p.pos || ""} #${p.number}`.trim(), p.walkup, p.entrance,
      { i: p.i, id: p.id, last: p.last }, pitcher);
    put(cardsBox,
      h("h3", { class: "cr-h" }, "PITCHERS"), h("p", { class: "field-hint cr-pad" }, ENTRANCE_FALLBACK),
      (d.pitchers || []).filter(shown).map((p) => card(p, true)),
      h("h3", { class: "cr-h" }, "HITTERS"), (d.hitters || []).filter(shown).map((p) => card(p, false)));
  }

  function renderTeam() {
    const d = st.teamData;
    if (finder.value !== st.filter) finder.value = st.filter;
    put(body,
      h("div", { class: "mp-bar" }, btn("ALL TEAMS", "ghost", backToTeams, "Goes back to the list of teams."),
        h("b", { class: "mp-team-name" }, d.full || d.name || "Team"), finder),
      cardsBox);
    drawCards();
  }

  async function loadMade() {
    const seq = ++st.seq;
    const r = await get("made");
    if (seq !== st.seq) return;
    if (!r.ok) { fail(r); put(body); return; }
    okay();
    st.made = r.data;
    const rows = madeEntries(r.data);
    put(body,
      h("p", { class: "lib-hint" }, "Your Road to the Show player is found by himself when the game starts; you only choose his songs. " + ENTRANCE_FALLBACK),
      rows.map((p) => playerCard(madeName(p), p.rtts ? "" : [p.team, p.bats ? "bats " + p.bats : ""].filter(Boolean).join(" · "),
        p.walkup, p.entrance, { made: p }, true)),
      r.data.exported ? null : h("p", { class: "field-hint" },
        r.data.message || "The list of players you created fills after one game with Music+ on."));
  }

  async function loadLists() {
    const seq = ++st.seq;
    await Promise.all([loadPlaylists(), st.songs ? null : loadSongs()]);
    if (seq !== st.seq) return;
    okay();
    const names = Object.keys(st.playlists);
    put(body,
      h("div", { class: "mp-bar" }, btn("NEW PLAYLIST", "mint", () => openPlaylist(null), "Starts a new playlist from songs in your songs folder."),
        h("span", { class: "field-hint" }, "A player with a playlist gets a different song from it each game.")),
      names.length ? names.map((n) => h("div", { class: "mp-player" },
        h("div", { class: "mp-player-head" }, h("span", { class: "mp-player-name" }, n),
          h("span", { class: "mp-btns" },
            btn("EDIT", "ghost", () => openPlaylist(n), "Rename this playlist, add songs to it or take songs out."),
            btn("DELETE", "ghost danger", () => removePlaylist(n), "Deletes this playlist; players that used it fall back to their walkupdb song."))),
        h("ul", { class: "mp-songs" }, st.playlists[n].map((s) => songLine(roleView({ source: "pick", songs: [s] }, "walkup").songs[0])))))
        : h("p", { class: "panel-note cr-pad" }, "You have no playlists yet."));
  }

  async function removePlaylist(name) {
    if (!await confirmDialog(`Deletes the playlist “${name}”. The MP3 files stay where they are.`, "DELETE PLAYLIST")) return;
    const r = await post("playlist", { name, files: [] });
    if (!r.ok) { toast(r.data.error, true); return; }
    toast(r.data.message || "Deleted.");
    closeSide();
    loadTab();
  }

  // ---- side panel: picker, playlist editor, start-point editor ----------------------------------------------------
  function closeSide() {
    st.side = null; side.hidden = true; layout.classList.add("nosid");
    if (!audio.paused) audio.pause();
  }
  function showSide(...kids) {
    if (!audio.paused) audio.pause();
    st.side = true; side.hidden = false; layout.classList.remove("nosid");
    put(side, ...kids);
  }

  /** The tick list of every song in the songs folder; `st.sel` is the ticked files in the order they were ticked. */
  function checklist(onchange, redraw) {
    const songs = (st.songs && st.songs.songs) || [];
    if (!songs.length) {
      return h("div", {}, h("p", { class: "field-hint" }, (st.songs && st.songs.message) || "The songs folder has no MP3 files yet."),
        h("div", { class: "mp-btns" }, btn("OPEN SONGS FOLDER", "ghost", openFolder, "Shows the songs folder in Explorer so you can drop your MP3 files in."),
          btn("LOOK AGAIN", "ghost", async () => { await loadSongs(); redraw(); }, "Reads the songs folder again after you added files.")));
    }
    const list = h("div", { class: "mp-check" });
    const find = h("input", { class: "code-search", type: "search", placeholder: "Search your songs", spellcheck: "false",
      "aria-label": "Search your songs", oninput: () => draw() });
    const draw = () => {
      const q = find.value.trim().toLowerCase();
      put(list, songs.filter((s) => !q || songText(s).toLowerCase().includes(q) || s.file.toLowerCase().includes(q)).map((s) => {
        const on = st.sel.includes(s.file);
        return h("label", { class: "mp-check-row" },
          h("input", { type: "checkbox", checked: on, onchange: (ev) => {
            st.sel = ev.target.checked ? st.sel.concat(s.file) : st.sel.filter((f) => f !== s.file);
            onchange(true); } }),
          h("span", { class: "mp-song-name" }, songText(s)),
          h("button", { class: "btn small ghost", type: "button", title: "Plays this song from its start point.",
            onclick: (ev) => { ev.preventDefault(); playFrom(s.file, s.start ? s.start.seconds : 0); } }, "HEAR"));
      }));
    };
    draw();
    return h("div", {}, find, list);
  }

  function openPicker(target, kind, label) {
    const cur = (target.made ? target.made[kind] : ((st.teamData.pitchers || []).concat(st.teamData.hitters || []).find((p) => p.i === target.i) || {})[kind]) || {};
    st.sel = cur.source === "pick" ? (cur.songs || []).map((s) => s.file).filter(Boolean) : [];
    const lists = Object.keys(st.playlists || {});
    const draw = () => {
      const name = target.made ? madeName(target.made) : ((st.teamData.pitchers || []).concat(st.teamData.hitters || []).find((p) => p.i === target.i) || {}).last;
      const pickList = h("select", { "aria-label": "Playlist", disabled: lists.length ? null : true },
        lists.length ? lists.map((n) => h("option", { value: n, selected: cur.playlist === n }, n)) : h("option", {}, "No playlists yet"));
      const useBtn = btn("USE THESE SONGS", "mint", async () => { if (await savePick(target, kind, { songs: st.sel })) closeSide(); },
        "Gives him the songs you ticked; with several, Music+ rotates through them.", !st.sel.length);
      showSide(
        h("h3", { class: "cr-title" }, label.split(" (")[0]), h("p", { class: "cr-badge" }, name || ""),
        h("p", { class: "field-hint" }, "Tick the songs from your songs folder, or use a playlist. " + NEXT_GAME),
        checklist(() => { useBtn.disabled = !st.sel.length; }, draw),
        h("div", { class: "mp-btns" }, useBtn),
        h("h3", { class: "cr-h" }, "OR A PLAYLIST"),
        h("div", { class: "mp-btns" }, pickList,
          btn("USE THIS PLAYLIST", "ghost", async () => { if (await savePick(target, kind, { playlist: pickList.value })) closeSide(); },
            "Gives him a song from this playlist each game.", !lists.length)),
        h("div", { class: "mp-btns" }, btn("CLOSE", "ghost", closeSide, "Closes this panel without changing anything.")));
    };
    Promise.all([st.songs ? null : loadSongs(), st.playlists ? null : loadPlaylists()]).then(() => { draw(); });
  }

  function openPlaylist(name) {
    const isNew = !name;
    st.sel = name ? (st.playlists[name] || []).map((s) => s.file).filter(Boolean) : [];
    let typed = name || "";
    const draw = async () => {
      if (!st.songs) await loadSongs();
      const nameBox = h("input", { class: "code-search", type: "text", value: typed, placeholder: "Playlist name",
        spellcheck: "false", "aria-label": "Playlist name", maxlength: 60, oninput: () => { typed = nameBox.value; } });
      const save = btn("SAVE PLAYLIST", "mint", async () => {
        const next = nameBox.value.trim();
        if (!next) { toast("Give the playlist a name first.", true); return; }
        if (name && next !== name) {
          const rr = await post("playlist", { old: name, new: next });
          if (!rr.ok) { toast(rr.data.error, true); return; }
          name = next;                       // it is renamed now; a failed save below must not try the old name again
          await loadPlaylists();
          loadTab();
        }
        const r = await post("playlist", playlistBody(next, st.sel, isNew));
        if (!r.ok) { toast(r.data.error, true); draw(); return; }
        toast((r.data.message || "Saved.") + " " + NEXT_GAME);
        closeSide();
        await loadPlaylists();
        loadTab();
      }, "Saves this playlist with the songs you ticked.", !st.sel.length);
      showSide(h("h3", { class: "cr-title" }, name ? "Edit playlist" : "New playlist"),
        h("p", { class: "field-hint" }, "Name it and tick its songs. A playlist needs at least one song."),
        nameBox, checklist(() => { save.disabled = !st.sel.length; }, draw),
        h("div", { class: "mp-btns" }, save, btn("CLOSE", "ghost", closeSide, "Closes this panel without changing anything.")));
    };
    draw();
  }

  // ---- start-point editor -----------------------------------------------------------------------------------------
  let playToken = 0;
  function playFrom(file, seconds) {
    const mine = ++playToken;                // only the newest request plays when the file finishes loading
    const go = () => { if (mine !== playToken) return; audio.currentTime = Math.max(0, seconds || 0); audio.play().catch(() => {}); };
    if (audio.dataset.file !== file) {
      audio.dataset.file = file;
      audio.src = fileUrl(file);
      audio.addEventListener("loadedmetadata", go, { once: true });
      audio.load();
    } else go();
  }

  function openStart(song) {
    st.edit = { file: song.file, text: song.text, saved: song.start, value: song.start ? song.start.seconds : 0 };
    drawStart();
  }

  function drawStart() {
    const e = st.edit;
    const shown = h("b", { class: "mp-start-val" }, clock(e.value) || "0:00");
    const move = (by) => { e.value = nudge(e.value, by); shown.textContent = clock(e.value); playFrom(e.file, e.value); };
    const save = async () => {
      const r = await post("start", { file: e.file, seconds: e.value });
      if (!r.ok) { toast(r.data.error, true); return; }
      toast((r.data.message || "Saved.") + " " + NEXT_GAME);
      e.saved = { seconds: e.value, by: "yours" };
      await loadSongs();
      drawStart();
      loadTab();
    };
    const clear = async () => {
      const r = await post("start", { file: e.file, seconds: null });
      if (!r.ok) { toast(r.data.error, true); return; }
      toast(r.data.message || "Done.");
      e.saved = null; e.value = 0;
      await loadSongs();
      drawStart();
      loadTab();
    };
    showSide(
      h("h3", { class: "cr-title" }, "Start point"), h("p", { class: "cr-badge" }, e.text),
      h("p", { class: "field-hint" }, "Where in the song the music starts when a player's turn comes."),
      h("div", { class: "mp-start" }, "Starts at ", shown),
      h("div", { class: "mp-btns" }, btn("PLAY FROM THE START", "mint", () => playFrom(e.file, e.value),
        "Plays the song from the start point shown above.")),
      h("div", { class: "mp-btns" }, NUDGES.map((n) => btn(signed(n) + " s", "ghost", () => move(n),
        `Moves the start point ${Math.abs(n)} ${Math.abs(n) === 1 ? "second" : "seconds"} ${n < 0 ? "earlier" : "later"} and plays it.`))),
      h("div", { class: "mp-btns" }, btn("USE WHERE IT IS NOW", "ghost", () => { e.value = Math.round(audio.currentTime * 10) / 10; drawStart(); },
        "Sets the start point to the moment the song is playing at right now.")),
      h("div", { class: "mp-btns" }, btn("SAVE AS MY START", "mint", save, "Saves this start point as yours; Music+ will not change it."),
        e.saved && e.saved.by === "yours" ? btn("TAKE MY START OUT", "ghost", clear, "Removes the start point you set.") : null),
      h("p", { class: "field-hint mp-how" }, startSentence(e.saved)),
      h("p", { class: "field-hint" }, NEXT_GAME),
      h("div", { class: "mp-btns" }, btn("CLOSE", "ghost", closeSide, "Closes this panel.")));
  }

  // ---- route ------------------------------------------------------------------------------------------------------
  let here = false;
  async function onRoute() {
    const want = location.hash.replace("#", "");
    if (want !== "music") { here = false; if (!audio.paused) audio.pause(); return; }
    if (here) return;
    here = true;
    renderTabs();
    await loadState();
    await Promise.all([loadSongs(), loadPlaylists(), loadMissing()]);
    loadTab();
  }
  window.addEventListener("hashchange", onRoute);
  if (location.hash.replace("#", "") === "music") route();
  onRoute();
})();
