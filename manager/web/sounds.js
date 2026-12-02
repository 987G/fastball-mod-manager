"use strict";
/* SOUNDS screen: the game's sounds by group, archives with their names and spoken lines, play / stop, exports, and
 * stream replacements in a mod. Loaded after app.js and create.js (defer); adds its own pill and screen, and uses
 * app.js's helpers (h, $, api, toast, confirmDialog, SCREENS, route) and create.js's window.createShared (uploads,
 * Saving-to line, exports dialog). Every request goes to /api/create/sounds/ (app/soundsapi.py). */
(() => {
  const C = "/api/create/";
  const get = (path, query) => api(C + "sounds/" + path + (query ? "?" + new URLSearchParams(query) : ""));
  const post = (path, body) => api(C + "sounds/" + path, body);
  const shared = () => window.createShared;
  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
  const put = (el, ...kids) => el.replaceChildren(...kids.flat(Infinity).filter((k) => k !== null && k !== undefined && k !== false));
  const btn = (label, cls, onclick, title) => h("button", { class: "btn small " + (cls || "ghost"), type: "button",
    onclick, title: title || null }, label);
  const secs = (s) => (s === null || s === undefined ? "" : s >= 60 ? `${Math.floor(s / 60)}:${String(Math.round(s % 60)).padStart(2, "0")}` : `${(+s).toFixed(1)} s`);
  const kb = (n) => (n >= 1048576 ? (n / 1048576).toFixed(1) + " MB" : Math.max(1, Math.round(n / 1024)) + " KB");

  // ---- pill, screen, settings field ------------------------------------------------------------------------------
  const builds = document.querySelector('#nav [data-screen="builds"]');
  builds.before(h("a", { class: "pill", href: "#sounds", "data-screen": "sounds" }, "SOUNDS"));
  SCREENS.push("sounds");
  const screen = h("section", { class: "screen create", id: "screen-sounds", hidden: true });
  $("main").append(screen);
  if (typeof FIELDS !== "undefined" && !FIELDS.some((f) => f[0] === "vgmstream")) {
    FIELDS.push(["vgmstream", "vgmstream decoder", "optional",
      "The vgmstream-cli.exe that plays sounds in ATRAC9 and sound banks; leave empty to use the one in the manager's tools\\vgmstream folder."]);
  }

  const st = { group: "reactions", catalog: null, archive: null, folder: "", query: "", rows: [], offset: 0,
    more: false, picked: null, info: null, seq: 0, playing: null };
  const tabs = h("div", { class: "pick-tabs cr-tabs", role: "tablist" });
  const search = h("input", { class: "code-search", type: "search", placeholder: "Search these sounds",
    spellcheck: "false", "aria-label": "Search sounds" });
  const crumbs = h("div", { class: "cr-crumbs" });
  const note = h("p", { class: "field-hint cr-pad", hidden: true });
  const list = h("div", { class: "cr-list", role: "list" });
  const err = h("div", { class: "state-error", hidden: true });
  const side = h("aside", { class: "cr-side" });
  const audio = h("audio", { class: "snd-audio", controls: true, preload: "none" });
  screen.append(h("div", { class: "cr-top" }, tabs),
    h("div", { class: "cr-layout" },
      h("section", { class: "panel cr-panel" },
        h("div", { class: "panel-head" }, h("h2", { class: "panel-h" }, "SOUNDS"),
          h("span", { class: "panel-count", id: "snd-count" })),
        h("p", { class: "lib-hint" }, "Every sound of the game. Pick one to hear it, export it, or put a WAV of your own in its place."),
        search, crumbs, note, err, list),
      side));

  let timer = null;
  search.addEventListener("input", () => {
    clearTimeout(timer);
    timer = setTimeout(() => { st.query = search.value.trim(); load(); }, 300);
  });

  function renderTabs() {
    const groups = st.catalog ? st.catalog.groups : [];
    put(tabs, ...groups.map((g) => h("button", { class: "pill small" + (st.group === g.id ? " active" : ""),
      type: "button", role: "tab", onclick: () => setGroup(g.id) }, `${g.label} (${g.count})`)));
  }

  function setGroup(id) {
    st.group = id; st.archive = null; st.folder = ""; st.query = ""; search.value = "";
    renderTabs();
    load();
  }

  async function loadCatalog() {
    put(list, h("p", { class: "panel-note cr-pad" }, "Reading the game's file list …"));
    const r = await get("catalog");
    if (!r.ok) { err.hidden = false; err.textContent = r.data.error; put(list); return; }
    st.catalog = r.data;
    renderTabs();
    load();
  }

  // ---- the list ---------------------------------------------------------------------------------------------------
  async function load(more) {
    const seq = ++st.seq;
    if (!more) { st.offset = 0; st.rows = []; }
    let r;
    if (st.group === "archives" && !st.archive) {
      r = { ok: true, data: null };
    } else if (st.group === "archives") {
      if (!more) put(list, h("p", { class: "panel-note cr-pad" }, "Reading the archive (the first time takes a few seconds) …"));
      r = await get("archive", { path: st.archive, folder: st.folder, q: st.query, offset: st.offset });
    } else {
      r = await get("list", { group: st.group, q: st.query, offset: st.offset });
    }
    if (seq !== st.seq) return;
    err.hidden = r.ok;
    if (!r.ok) { err.textContent = r.data.error; put(list); return; }
    render(r.data, more);
  }

  function row(label, sub, onclick, cls, extra) {
    return h("button", { class: "cr-row snd-row " + (cls || ""), type: "button", onclick, "data-id": cls === "dir" ? null : extra && extra.id },
      h("span", { class: "snd-row-main" }, h("span", { class: "cr-row-name" }, label),
        extra && extra.script ? h("span", { class: "snd-line" }, "“" + extra.script + "”") : null),
      h("span", { class: "cr-row-sub" }, sub));
  }

  function soundSub(s) {
    if (s.kind === "pause") return "pause " + secs(s.seconds);
    if (s.kind === "empty") return "no sound";
    if (s.kind === "script") return "script";
    const bits = [s.codec === "bank" ? (s.label || "bank") : s.codec, s.seconds ? secs(s.seconds) : null];
    if (s.needs_vgmstream && st.catalog && !st.catalog.vgmstream.found) bits.push("needs vgmstream");
    return bits.filter(Boolean).join(" · ");
  }

  function render(data, more) {
    const rows = [];
    let count = "";
    note.hidden = true;
    if (st.group === "archives" && !st.archive) {
      put(crumbs, h("span", {}, "Archives"));
      for (const a of st.catalog.archives) {
        rows.push(row(a.label, `${a.name} · ${a.count} samples`, () => { st.archive = a.id; st.folder = ""; st.query = ""; search.value = ""; load(); }, "dir"));
      }
      count = st.catalog.archives.length + " ARCHIVES";
      put(list, ...rows);
      $("snd-count").textContent = count;
      return;
    }
    if (st.group === "archives") {
      const parts = st.folder ? st.folder.split("/") : [];
      put(crumbs,
        h("button", { class: "cr-crumb", type: "button", onclick: () => { st.archive = null; load(); } }, "Archives"), " / ",
        h("button", { class: "cr-crumb", type: "button", onclick: () => { st.folder = ""; load(); } }, data.label),
        ...parts.map((p, i) => [" / ", h("button", { class: "cr-crumb", type: "button",
          onclick: () => { st.folder = parts.slice(0, i + 1).join("/"); load(); } }, p)]).flat(),
        st.query ? " · search results" : "");
      if (data.problem) { note.hidden = false; note.textContent = data.problem; }
      if (!more && !st.query) {
        if (st.folder) rows.push(row("..", "up", () => { st.folder = parts.slice(0, -1).join("/"); load(); }, "dir"));
        for (const f of data.folders) {
          rows.push(row(f.name + "/", f.count + (f.count === 1 ? " sample" : " samples"), () => { st.folder = (st.folder ? st.folder + "/" : "") + f.name; load(); }, "dir"));
        }
      }
    } else {
      put(crumbs, h("span", {}, st.query ? "Search results" : ""));
    }
    for (const s of data.rows) {
      const label = st.group === "archives" && st.query && s.folder ? `${s.folder}/${s.name}` : (s.folder && st.group !== "archives" ? `${s.folder}/${s.name}` : s.name);
      rows.push(row(label, soundSub(s), () => pick(s.id), st.picked === s.id ? "on" : "", s));
    }
    st.offset = data.offset + data.rows.length;
    st.more = data.more;
    if (!more && !data.rows.length && !(data.folders || []).length) {
      rows.push(h("p", { class: "field-hint cr-pad" }, st.query ? "No sound matches that." : "No sounds here."));
    }
    if (data.more) {
      const moreBtn = btn("SHOW MORE", "ghost snd-more", () => { moreBtn.remove(); load(true); }, "Shows the next sounds of this list.");
      rows.push(moreBtn);
    }
    if (more) {
      list.append(...rows);
    } else {
      put(list, ...rows);
      list.scrollTop = 0;
    }
    const nf = (data.folders || []).length;
    $("snd-count").textContent = !data.total && nf && !st.query ? `${nf} ${nf === 1 ? "FOLDER" : "FOLDERS"}`
      : `${data.total} ${data.total === 1 ? "SOUND" : "SOUNDS"}`;
  }

  // ---- the inspector ----------------------------------------------------------------------------------------------
  async function pick(id) {
    if (st.info && st.info.id !== id) stop();
    st.picked = id;
    for (const r of list.querySelectorAll(".snd-row")) r.classList.toggle("on", r.dataset.id === id);
    const r = await get("info", { id });
    if (!r.ok) { toast(r.data.error, true); return; }
    st.info = r.data;
    renderSide();
  }

  const status = h("p", { class: "field-hint snd-status", "aria-live": "polite" });

  function renderSide() {
    const f = st.info;
    if (!f) { put(side, h("p", { class: "panel-note" }, "Pick a sound on the left.")); return; }
    const details = [f.codec === "bank" ? "Sound bank" : f.codec, f.channels ? `${f.channels} channel${f.channels === 1 ? "" : "s"}` : null,
      f.rate ? `${f.rate} Hz` : null, f.seconds ? secs(f.seconds) : null, f.kind !== "clip" && f.size ? kb(f.size) : null].filter(Boolean).join(" · ");
    const stream = f.kind === "stream";
    put(side,
      h("h3", { class: "card-title cr-title" }, f.name),
      h("p", { class: "panel-path" }, f.kind === "clip" ? `${f.archive} archive · ${f.folder || "top"}` : f.file),
      details ? h("p", { class: "panel-note" }, details + (f.changed_by_mods ? " · a mod changes this file in your game; this is the original" : "")) : null,
      f.label ? h("p", { class: "panel-note" }, "Bank: " + f.label + (f.sounds ? ` · ${f.sounds} sounds (PLAY plays the first)` : "")) : null,
      f.script ? h("blockquote", { class: "snd-script" }, f.script) : null,
      f.in_mod ? h("p", { class: "cr-badge" }, "YOUR MOD HAS ITS OWN COPY") : null,
      f.why ? h("p", { class: "cr-badge warn" }, f.why) : null,
      audio, status,
      h("div", { class: "cr-actions" },
        f.playable ? btn("PLAY", "mint", () => play(false), "Plays the game's own sound here.") : null,
        f.in_mod ? btn("PLAY MINE", "mint", () => play(true), "Plays your mod's copy of this sound.") : null,
        btn("STOP", "ghost", stop, "Stops the sound."),
        f.playable ? btn("EXPORT WAV", "ghost", () => exportWav(false), "Saves the sound as a WAV in your Downloads folder.") : null,
        f.kind !== "clip" || f.sample === "clip" ? btn("EXPORT ORIGINAL FILE", "ghost", exportOriginal, "Saves the game's own file of this sound in your Downloads folder.") : null),
      h("div", { class: "cr-actions" },
        f.can_replace ? btn("REPLACE WITH WAV", "mint", () => replace(), "Puts a WAV you pick into your mod in place of this sound.") : null,
        f.in_mod ? btn("PUT BACK THE ORIGINAL", "ghost danger", putBack, "Takes your mod's copy out.") : null),
      f.can_replace ? h("p", { class: "field-hint" }, "Your WAV is made to fit: the same rate and number of channels as the game's sound. A sound that repeats in the game needs a WAV whose end runs smoothly into its start. You can also drop a WAV here.")
        : h("p", { class: "field-hint" }, f.replace_why),
      stream && shared() ? shared().savingLine(f.saving, () => pick(f.id)) : null,
      f.kind === "bank" ? bankBox : null);
    if (f.kind === "bank") loadBank(f);
  }

  // ---- the sounds inside a bank (GET sounds/bank): each one replaced or put back on its own, by "#<index>" -----
  const bankBox = h("div", { class: "snd-bank" });

  async function loadBank(f) {
    put(bankBox, h("h4", { class: "panel-h snd-bank-h" }, "IN THIS BANK"), h("p", { class: "field-hint" }, "Loading …"));
    const r = await get("bank", { id: f.id });
    if (st.info !== f) return;
    if (!r.ok) { put(bankBox, h("p", { class: "field-hint" }, r.data.error)); return; }
    const rows = r.data.sounds.map((w) => h("div", { class: "snd-bank-row", role: "listitem" },
      h("div", { class: "snd-bank-name" }, h("span", {}, w.name),
        h("span", { class: "snd-bank-sub" }, [w.seconds ? secs(w.seconds) : null, `${w.channels} channel${w.channels === 1 ? "" : "s"}`,
          w.loops ? "repeats" : null, w.mine ? "YOURS" : null].filter(Boolean).join(" · "))),
      h("div", { class: "cr-actions" },
        w.can_replace ? btn("REPLACE WITH WAV", "mint", () => replaceInBank(f, w),
          "Puts a WAV you pick into your mod in place of this sound.") : null,
        w.mine ? btn("PUT BACK", "ghost danger", () => putBackInBank(f, w), "Takes your mod's copy of this sound out.") : null),
      w.can_replace ? null : h("p", { class: "field-hint" }, w.replace_why)));
    put(bankBox, h("h4", { class: "panel-h snd-bank-h" }, "IN THIS BANK"),
      h("p", { class: "field-hint" }, "Your WAV is made to fit each sound. It goes into the bank at your next Play."),
      h("div", { class: "snd-bank-list", role: "list" }, rows),
      shared() ? shared().savingLine(r.data.saving, () => pick(f.id)) : null);
  }

  async function replaceInBank(f, w) {
    const file = await shared().pickFile(".wav,audio/wav,audio/x-wav");
    if (!file) return;
    status.textContent = "Making your WAV fit and saving it …";
    try {
      const up = await shared().upload(file, false);
      const r = await post("bank-replace", { id: f.id, sound: w.key, upload: up });
      if (!r.ok) throw new Error(r.data.error);
      status.textContent = "";
      const when = r.data.mod_on === false ? `${r.data.mod} is switched off, so it goes into the game once you switch it on.`
        : "It goes into the game at your next Play.";
      toast(`${w.name} saved in ${r.data.mod}${r.data.note ? " (" + r.data.note + ")" : ""}. ${when}`);
      loadBank(f);
    } catch (e) {
      status.textContent = "";
      toast(e.message, true);
    }
  }

  async function putBackInBank(f, w) {
    if (!await confirmDialog(`Takes your mod's copy of ${w.name} out; the game's own sound comes back at your next Play.`, "PUT BACK")) return;
    const r = await post("bank-put-back", { id: f.id, sound: w.mine.startsWith("#") ? w.key : w.name });
    if (!r.ok) { toast(r.data.error, true); return; }
    loadBank(f);
  }

  async function waitJob(job) {
    let s = job;
    while (s.running) {
      await sleep(400);
      const r = await get("job", { id: s.job });
      if (!r.ok) throw new Error(r.data.error || "The job was lost.");
      s = r.data;
    }
    if (s.error) throw new Error(s.error);
    return s;
  }

  async function play(mine) {
    const f = st.info;
    stop();
    status.textContent = "Getting the sound ready …";
    try {
      const r = await post("play", { id: f.id, mine });
      if (!r.ok) throw new Error(r.data.error);
      await waitJob(r.data);
      if (st.info !== f) return;
      audio.src = C + "sounds/wav?" + new URLSearchParams({ id: f.id, mine: mine ? "1" : "", t: Date.now() });
      await audio.play().catch(() => {});
      status.textContent = mine ? "Playing your copy." : "Playing the game's sound.";
    } catch (e) {
      status.textContent = "";
      toast(e.message, true);
    }
  }

  function stop() {
    audio.pause();
    if (audio.src) audio.currentTime = 0;
    status.textContent = "";
  }

  async function exportWav(mine) {
    const f = st.info;
    status.textContent = "Getting the sound ready …";
    try {
      let r = await post("export", { id: f.id, what: "wav", mine });
      if (r.ok && r.data.job) {
        await waitJob(r.data.job);
        r = await post("export", { id: f.id, what: "wav", mine });
      }
      if (!r.ok) throw new Error(r.data.error);
      status.textContent = "";
      shared().exportsDone(`Saved ${r.data.saved_to}.`);
    } catch (e) {
      status.textContent = "";
      toast(e.message, true);
    }
  }

  async function exportOriginal() {
    const r = await post("export", { id: st.info.id, what: "original" });
    if (!r.ok) { toast(r.data.error, true); return; }
    shared().exportsDone(`Saved ${r.data.saved_to}.`);
  }

  async function replace(fileArg) {
    const f = st.info;
    const file = fileArg instanceof File ? fileArg : await shared().pickFile(".wav,audio/wav,audio/x-wav");
    if (!file) return;
    status.textContent = "Making your WAV fit and saving it …";
    try {
      const up = await shared().upload(file, false);
      const r = await post("replace", { id: f.id, upload: up });
      if (!r.ok) throw new Error(r.data.error);
      status.textContent = "";
      const when = r.data.mod_on === false ? `${r.data.mod} is switched off, so it goes into the game once you switch it on.`
        : "It goes into the game at your next Play.";
      toast(`${f.name} saved in ${r.data.mod}${r.data.note ? " (" + r.data.note + ")" : ""}. ${when}`);
      pick(f.id);
    } catch (e) {
      status.textContent = "";
      toast(e.message, true);
    }
  }

  async function putBack() {
    const f = st.info;
    if (!await confirmDialog(`Takes your mod's copy of ${f.name} out; the game's own sound comes back at your next Play.`, "PUT BACK THE ORIGINAL")) return;
    const r = await post("put-back", { id: f.id });
    if (!r.ok) { toast(r.data.error, true); return; }
    stop();
    pick(f.id);
  }

  side.addEventListener("dragover", (ev) => { if (st.info && st.info.can_replace) ev.preventDefault(); });
  side.addEventListener("drop", (ev) => {
    ev.preventDefault();
    const file = ev.dataTransfer.files[0];
    if (file && st.info && st.info.can_replace) replace(file);
  });

  let started = false;
  function onRoute() {
    const want = location.hash.replace("#", "");
    if (want !== "sounds") { if (!audio.paused) stop(); return; }
    if (!started) { started = true; loadCatalog(); renderSide(); }
  }
  window.addEventListener("hashchange", onRoute);
  if (location.hash.replace("#", "") === "sounds") route();
  onRoute();
})();
