"use strict";
/* GAME FILES and TEXTURES screens (+ uniform schedule, uniform list, jersey builder). Loaded after app.js (defer):
 * it adds its own nav pills and screens, and uses app.js's helpers (h, $, api, toast, dialog, confirmDialog,
 * noticeDialog, SCREENS, route). Every request goes to /api/create/ (app/createapi.py). */
(() => {
  const C = "/api/create/";
  const enc = encodeURIComponent;
  const get = (path, query) => api(C + path + (query ? "?" + new URLSearchParams(query) : ""));
  const post = (path, body) => api(C + path, body);
  const kb = (n) => (n >= 1048576 ? (n / 1048576).toFixed(1) + " MB" : Math.max(1, Math.round(n / 1024)) + " KB");
  const btn = (label, cls, onclick, title) => h("button", { class: "btn small " + (cls || "ghost"), type: "button",
    onclick, title: title || null }, label);
  /** el's children set to these (null, undefined and false left out, arrays flattened). */
  const put = (el, ...kids) => el.replaceChildren(...kids.flat(Infinity).filter((k) => k !== null && k !== undefined && k !== false));
  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

  // ---- screens and pills ------------------------------------------------------------------------------------------
  const builds = document.querySelector('#nav [data-screen="builds"]');
  for (const [id, label] of [["textures", "TEXTURES"], ["files", "GAME FILES"]]) {
    builds.before(h("a", { class: "pill", href: "#" + id, "data-screen": id }, label));
    SCREENS.push(id);
  }
  const filesScreen = h("section", { class: "screen create", id: "screen-files", hidden: true });
  const texScreen = h("section", { class: "screen create", id: "screen-textures", hidden: true });
  $("main").append(texScreen, filesScreen);

  // ---- shared: uploads, saving-to, exports ------------------------------------------------------------------------
  /** A file (a PNG for textures: other pictures are turned into PNG here) sent to the manager; its upload id. */
  async function upload(file, asPng) {
    let blob = file;
    if (asPng && file.type !== "image/png") blob = await toPng(file);
    let resp;
    try {
      resp = await fetch(C + "upload", { method: "POST", headers: { "Content-Type": "application/octet-stream" },
        body: blob });
    } catch (err) {
      throw new Error("The manager is not answering.");
    }
    const data = await resp.json().catch(() => ({}));
    if (!resp.ok) throw new Error(data.error || "The file could not be sent.");
    return data.upload;
  }

  /** A JPG or WEBP picture as a PNG blob (the page draws it and saves it again). */
  async function toPng(file) {
    const bmp = await createImageBitmap(file).catch(() => null);
    if (!bmp) throw new Error("That file is not a picture the page can read; use a PNG.");
    const cv = h("canvas", { width: bmp.width, height: bmp.height });
    cv.getContext("2d").drawImage(bmp, 0, 0);
    return new Promise((resolve) => cv.toBlob(resolve, "image/png"));
  }

  function pickFile(accept) {
    return new Promise((resolve) => {
      const input = h("input", { type: "file", accept, hidden: true });
      input.addEventListener("change", () => { resolve(input.files[0] || null); input.remove(); });
      document.body.append(input);
      input.click();
    });
  }

  /** "Saving to" line: the mod edits of `kind` go into, with CHANGE. */
  function savingLine(target, onChanged) {
    const name = target ? target.name + (target.new ? " (made when you save)" : "") : "";
    return h("p", { class: "cr-saving" }, "Saving to: ", h("b", {}, name), " ",
      btn("CHANGE", "ghost", () => savingDialog(onChanged), "Choose which mod your changes go into."));
  }

  async function savingDialog(onChanged) {
    const res = await get("saving", { kind: "files" });
    if (!res.ok) { toast(res.data.error, true); return; }
    const s = res.data;
    const auto = h("input", { type: "radio", name: "cr-sv", id: "cr-sv-auto", checked: s.mode === "auto" });
    const one = h("input", { type: "radio", name: "cr-sv", id: "cr-sv-one", checked: s.mode === "one",
      disabled: !s.mods.length });
    const sel = h("select", { id: "cr-sv-mod", onchange: () => { one.checked = true; } },
      s.mods.map((m) => h("option", { value: m.id, selected: m.id === s.mod }, m.name)));
    dialog("SAVING TO", [
      h("p", { class: "modal-text" }, "Your changes are saved in a mod, and go into the game at your next Play."),
      h("div", { class: "field check" }, auto, h("label", { for: "cr-sv-auto" },
        "A mod for each kind: My Uniforms, My Bats, My Stadiums, My Menus, My Game Files, My Sounds")),
      h("div", { class: "field check" }, one, h("label", { for: "cr-sv-one" }, "Always this mod:")),
      s.mods.length ? h("div", { class: "field" }, sel)
        : h("p", { class: "field-hint" }, "You have no mod of your own yet; NEW MOD on the MODS screen makes one."),
    ], [{ label: "SAVE", kind: "mint", submit: true }, { label: "CANCEL", onclick: (close) => close() }],
    async () => {
      const body = one.checked ? { mode: "one", mod: sel.value } : { mode: "auto" };
      const r = await post("saving", body);
      if (!r.ok) { toast(r.data.error, true); return; }
      modalClose();
      if (onChanged) onChanged();
    });
  }

  function exportsDone(text) {
    dialog("SAVED", [h("p", { class: "modal-text" }, text)], [
      { label: "OPEN FOLDER", kind: "mint", onclick: async (close) => {
        close();
        const r = await post("open", { what: "exports" });
        if (!r.ok) toast(r.data.error, true);
      } },
      { label: "OK", onclick: (close) => close() }]);
  }

  async function waitJob(job, onTick) {
    let st = job;
    while (st.running) {
      await sleep(700);
      const r = await get("tex/job", { id: st.job });
      if (!r.ok) throw new Error(r.data.error || "The job was lost.");
      st = r.data;
      if (onTick) onTick(st);
    }
    if (st.error) throw new Error(st.error);
    return st;
  }

  function wrote(data, what) {
    const when = data.mod_on === false ? `${data.mod} is switched off, so it goes into the game once you switch it on.`
      : "It goes into the game at your next Play.";
    toast(`${what} saved in ${data.mod}${data.note ? " (" + data.note + ")" : ""}. ${when}`);
  }

  // ================================================================================================================
  // GAME FILES
  // ================================================================================================================
  const gf = { folder: "", list: null, query: "", results: null, picked: null, info: null, seq: 0 };
  const gfSearch = h("input", { class: "code-search", type: "search", placeholder: "Search every game file",
    spellcheck: "false", "aria-label": "Search game files" });
  const gfCrumbs = h("div", { class: "cr-crumbs" });
  const gfList = h("div", { class: "cr-list", role: "list" });
  const gfError = h("div", { class: "state-error", hidden: true });
  const gfSide = h("aside", { class: "cr-side" });
  filesScreen.append(h("div", { class: "cr-layout" },
    h("section", { class: "panel cr-panel" },
      h("div", { class: "panel-head" }, h("h2", { class: "panel-h" }, "GAME FILES"),
        h("span", { class: "panel-count", id: "cr-files-count" })),
      h("p", { class: "lib-hint" }, "Every file of the game. Pick one to see it, export it or change it in a mod of your own."),
      gfSearch, gfCrumbs, gfError, gfList),
    gfSide));
  let gfTimer = null;
  gfSearch.addEventListener("input", () => {
    clearTimeout(gfTimer);
    gfTimer = setTimeout(() => { gf.query = gfSearch.value.trim(); gfLoad(); }, 250);
  });

  async function gfLoad() {
    const seq = ++gf.seq;
    const res = gf.query ? await get("files/search", { q: gf.query }) : await get("files", { folder: gf.folder });
    if (seq !== gf.seq) return;
    gfError.hidden = res.ok;
    if (!res.ok) { gfError.textContent = res.data.error; put(gfList, ); return; }
    gfRender(res.data);
  }

  function gfRow(label, sub, onclick, cls) {
    return h("button", { class: "cr-row " + (cls || ""), type: "button", onclick }, h("span", { class: "cr-row-name" }, label),
      h("span", { class: "cr-row-sub" }, sub));
  }

  function gfRender(data) {
    const parts = gf.folder ? gf.folder.split("/") : [];
    put(gfCrumbs, ...(gf.query ? [h("span", {}, "Search results")] : [
      h("button", { class: "cr-crumb", type: "button", onclick: () => { gf.folder = ""; gfLoad(); } }, "romfs"),
      ...parts.map((p, i) => [" / ", h("button", { class: "cr-crumb", type: "button",
        onclick: () => { gf.folder = parts.slice(0, i + 1).join("/"); gfLoad(); } }, p)]).flat()]));
    const rows = [];
    if (gf.query) {
      for (const f of data.results) rows.push(gfRow(f.path, kb(f.size), () => gfPick(f.path), gf.picked === f.path ? "on" : ""));
      if (data.more) rows.push(h("p", { class: "field-hint cr-pad" }, "More files match; type more of the name."));
      if (!data.results.length) rows.push(h("p", { class: "field-hint cr-pad" }, "No game file matches that."));
      $("cr-files-count").textContent = data.results.length + (data.more ? "+" : "") + " FOUND";
    } else {
      if (gf.folder) {
        rows.push(gfRow("..", "up", () => { gf.folder = parts.slice(0, -1).join("/"); gfLoad(); }, "dir"));
      }
      for (const d of data.dirs) {
        rows.push(gfRow(d.name + "/", d.count + " files", () => { gf.folder = (gf.folder ? gf.folder + "/" : "") + d.name; gfLoad(); }, "dir"));
      }
      for (const f of data.files) rows.push(gfRow(f.name, kb(f.size), () => gfPick(f.path), gf.picked === f.path ? "on" : ""));
      $("cr-files-count").textContent = data.dirs.length + data.files.length + " HERE";
    }
    put(gfList, ...rows);
    gfList.scrollTop = 0;
  }

  async function gfPick(path) {
    gf.picked = path;
    for (const row of gfList.querySelectorAll(".cr-row")) row.classList.toggle("on", row.firstChild.textContent === path || row.firstChild.textContent === path.split("/").pop());
    const res = await get("files/info", { path });
    if (!res.ok) { toast(res.data.error, true); return; }
    gf.info = res.data;
    gfRenderSide();
  }

  function gfRenderSide() {
    const f = gf.info;
    if (!f) { put(gfSide, h("p", { class: "panel-note" }, "Pick a file on the left.")); return; }
    const preview = h("div", { class: "cr-preview" });
    if (f.kind === "image") {
      preview.append(h("img", { class: "cr-img", alt: f.path, src: C + "files/raw?path=" + enc(f.path) }));
    } else if (f.kind === "text") {
      get("files/text", { path: f.path }).then((r) => {
        put(preview, r.ok ? h("pre", { class: "cr-text" }, r.data.text + (r.data.cut ? "\n… (the rest is not shown)" : ""))
          : h("p", { class: "field-hint" }, r.data.error));
      });
    } else if (f.kind === "texture") {
      preview.append(h("p", { class: "panel-note" }, "A texture pack: its textures open on the TEXTURES screen."),
        btn("OPEN ITS TEXTURES", "mint", () => openPackFromFiles(f.path)));
    } else {
      preview.append(h("p", { class: "panel-note" }, "The manager can't show this kind of file; EXPORT saves a copy you can open elsewhere."));
    }
    put(gfSide, 
      h("h3", { class: "card-title cr-title" }, f.path.split("/").pop()),
      h("p", { class: "panel-path" }, f.path),
      h("p", { class: "panel-note" }, kb(f.size) + (f.changed_by_mods ? " · a mod changes this file in your game; this is the original" : "")),
      f.in_mod ? h("p", { class: "cr-badge" }, "YOUR MOD HAS ITS OWN COPY") : null,
      preview,
      h("div", { class: "cr-actions" },
        btn("EXPORT", "ghost", gfExport, "Saves a copy of the game's original file in your Downloads folder."),
        btn("REPLACE IN MY MOD", "mint", gfReplace, "Puts a file you pick into your mod in place of this one."),
        f.editable ? btn("EDIT A COPY IN MY MOD", "ghost", gfEditCopy, f.editable === "text"
          ? "Copies this file into your mod and opens it in Notepad." : "Copies this picture into your mod and opens it in Paint.") : null,
        f.in_mod ? btn("PUT BACK THE ORIGINAL", "ghost danger", gfPutBack, "Takes your mod's copy out.") : null),
      savingLine(f.saving.target, () => gfPick(f.path)));
  }

  async function gfExport() {
    const r = await post("files/export", { path: gf.info.path });
    if (!r.ok) { toast(r.data.error, true); return; }
    exportsDone(`Saved ${r.data.saved_to}.`);
  }

  async function gfReplace(fileArg) {
    const file = fileArg instanceof File ? fileArg : await pickFile("");
    if (!file) return;
    try {
      const up = await upload(file, false);
      const r = await post("files/replace", { path: gf.info.path, upload: up });
      if (!r.ok) throw new Error(r.data.error);
      wrote(r.data, gf.info.path.split("/").pop());
      gfPick(gf.info.path);
    } catch (err) { toast(err.message, true); }
  }

  async function gfEditCopy() {
    const r = await post("files/edit-copy", { path: gf.info.path });
    if (!r.ok) { toast(r.data.error, true); return; }
    toast(r.data.mod_on === false ? `Your copy in ${r.data.mod} is open. ${r.data.mod} is switched off, so your change goes into the game once you switch it on.`
      : `Your copy in ${r.data.mod} is open; save it there and it goes into the game at your next Play.`);
    gfPick(gf.info.path);
  }

  async function gfPutBack() {
    if (!await confirmDialog(`Takes your mod's copy of ${gf.info.path.split("/").pop()} out; the game's own file comes back at your next Play.`, "PUT BACK THE ORIGINAL")) return;
    const r = await post("files/put-back", { path: gf.info.path });
    if (!r.ok) { toast(r.data.error, true); return; }
    gfPick(gf.info.path);
  }

  gfSide.addEventListener("dragover", (ev) => { if (gf.info) ev.preventDefault(); });
  gfSide.addEventListener("drop", (ev) => {
    ev.preventDefault();
    const file = ev.dataTransfer.files[0];
    if (file && gf.info) gfReplace(file);
  });

  // ================================================================================================================
  // TEXTURES
  // ================================================================================================================
  const FILTERS = [["uniforms", "UNIFORMS"], ["bats", "BATS"], ["stadiums", "STADIUMS"], ["menus", "MENUS & LOADING SCREENS"]];
  const TOOLS = [["grid", "TEXTURES"], ["schedule", "UNIFORM SCHEDULE"], ["list", "UNIFORM LIST"], ["builder", "JERSEY BUILDER"]];
  if (window.PlayerView) TOOLS.push(["player", "ON A PLAYER"]);   // player3d.js
  const tx = { kind: "uniforms", tool: "grid", catalog: {}, league: null, team: null, slot: null, group: null,
    packFilter: "", pack: null, job: null, ready: new Set(), failed: {}, picked: null, view: "original",
    zoom: 0, surface: false, search: "", seq: 0 };
  const txFilters = h("div", { class: "pick-tabs cr-tabs", role: "tablist" });
  const txTools = h("div", { class: "pick-tabs cr-tabs", role: "tablist" });
  const txPicker = h("div", { class: "cr-picker" });
  const txMain = h("section", { class: "panel cr-panel" });
  const txSide = h("aside", { class: "cr-side" });
  texScreen.append(h("div", { class: "cr-top" }, txFilters, txTools),
    h("div", { class: "cr-layout three" }, txPicker, txMain, txSide));

  function renderTabs() {
    put(txFilters, ...FILTERS.map(([k, label]) => h("button", { class: "pill small" + (tx.kind === k ? " active" : ""),
      type: "button", role: "tab", onclick: () => setKind(k) }, label)));
    txTools.hidden = tx.kind !== "uniforms";
    put(txTools, ...TOOLS.map(([k, label]) => h("button", { class: "pill small" + (tx.tool === k ? " active" : ""),
      type: "button", role: "tab", onclick: () => setTool(k) }, label)));
  }

  async function setKind(kind) {
    tx.kind = kind;
    if (kind !== "uniforms") tx.tool = "grid";
    renderTabs();
    await loadCatalog();
  }

  function setTool(tool) {
    tx.tool = tool;
    renderTabs();
    renderMain();
  }

  async function loadCatalog() {
    if (!tx.catalog[tx.kind]) {
      put(txPicker, h("p", { class: "panel-note cr-pad" }, "Reading the game's file list …"));
      const r = await get("tex/catalog", { kind: tx.kind });
      if (!r.ok) { put(txPicker, h("div", { class: "state-error" }, r.data.error)); return; }
      tx.catalog[tx.kind] = r.data;
    }
    renderPicker();
    renderMain();
  }

  const sel = (label, items, value, onchange) => h("div", { class: "field" }, h("label", {}, label),
    h("select", { onchange: (ev) => onchange(ev.target.value) },
      items.map(([v, text]) => h("option", { value: v, selected: v === value }, text))));

  function slotPacks() {
    const cat = tx.catalog.uniforms;
    const league = cat.groups.find((g) => g.name === tx.league) || cat.groups[0];
    if (!league) return { league: null, team: null, slot: null };
    const team = league.teams.find((t) => t.name === tx.team) || league.teams[0];
    const slot = team.slots.find((s) => s.name === tx.slot) || team.slots.find((s) => s.name === "HOME") || team.slots[0];
    tx.league = league.name; tx.team = team.name; tx.slot = slot.name;
    return { league, team, slot };
  }

  function renderPicker() {
    const cat = tx.catalog[tx.kind];
    if (!cat) return;
    const packBtn = (p) => h("button", { class: "cr-row" + (tx.pack && tx.pack.path === p.path ? " on" : ""), type: "button",
      onclick: () => openPack(p.path) }, h("span", { class: "cr-row-name" }, p.label), h("span", { class: "cr-row-sub" }, p.name));
    if (tx.kind === "uniforms") {
      if (!cat.groups.length) { put(txPicker, h("p", { class: "panel-note cr-pad" }, "The game has no uniform packs.")); return; }
      const { league, team, slot } = slotPacks();
      put(txPicker, 
        sel("LEAGUE", cat.groups.map((g) => [g.name, g.label]), league.name, (v) => { tx.league = v; tx.team = null; tx.slot = null; renderPicker(); renderMain(); }),
        sel("TEAM", league.teams.map((t) => [t.name, t.label === t.name ? t.name : `${t.label} (${t.name})`]), team.name,
          (v) => { tx.team = v; tx.slot = null; renderPicker(); renderMain(); }),
        sel("UNIFORM", team.slots.map((s) => [s.name, s.label === s.name ? s.name : `${s.label} (${s.name})`]), slot.name,
          (v) => { tx.slot = v; renderPicker(); renderMain(); }),
        h("div", { class: "cr-list" }, slot.packs.map(packBtn)));
      return;
    }
    const group = cat.groups.find((g) => g.name === tx.group) || cat.groups[0];
    if (!group) { put(txPicker, h("p", { class: "panel-note cr-pad" }, "The game has no packs of this kind.")); return; }
    tx.group = group.name;
    const filter = h("input", { class: "code-search", type: "search", placeholder: "Find a pack", value: tx.packFilter,
      spellcheck: "false" });
    const list = h("div", { class: "cr-list" });
    const fill = () => {
      const q = tx.packFilter.toUpperCase();
      const shown = group.packs.filter((p) => !q || (p.path + " " + p.label).toUpperCase().includes(q));
      put(list, ...shown.slice(0, 300).map(packBtn),
        shown.length > 300 ? h("p", { class: "field-hint cr-pad" }, `${shown.length - 300} more; type part of a name.`) : null);
    };
    filter.addEventListener("input", () => { tx.packFilter = filter.value; fill(); });
    put(txPicker, 
      sel(tx.kind === "stadiums" ? "PARK" : "FOLDER", cat.groups.map((g) => [g.name, `${g.label} (${g.packs.length})`]), group.name,
        (v) => { tx.group = v; tx.packFilter = ""; renderPicker(); }),
      filter, list);
    fill();
  }

  // ---- a pack in the grid ---------------------------------------------------------------------------------------
  let txPoll = null;
  async function openPack(path) {
    const seq = ++tx.seq;
    clearTimeout(txPoll);
    const r = await get("tex/pack", { path });
    if (seq !== tx.seq) return;
    if (!r.ok) { toast(r.data.error, true); return; }
    tx.pack = r.data;
    tx.ready = new Set(); tx.failed = {}; tx.picked = null; tx.search = "";
    tx.tool = "grid";
    renderTabs(); renderPicker(); renderMain(); renderSide();
    const t = await post("tex/thumbs", { path });
    if (!t.ok) { toast(t.data.error, true); return; }
    thumbStatus(t.data, seq);
  }

  async function reloadPack() {
    if (!tx.pack) return;
    const r = await get("tex/pack", { path: tx.pack.path });
    if (!r.ok) return;
    tx.pack = r.data;
    renderMain(); renderSide();
  }

  function thumbStatus(st, seq) {
    if (seq !== tx.seq) return;
    tx.job = st;
    for (const i of st.ready) {
      if (!tx.ready.has(i)) { tx.ready.add(i); showThumb(i); }
    }
    for (const [i, why] of Object.entries(st.failed || {})) {
      if (!(i in tx.failed)) { tx.failed[i] = why; failThumb(Number(i), why); }
    }
    const line = $("cr-tex-progress");
    if (line) line.textContent = st.error ? st.error : st.running ? `Drawing pictures: ${st.done} of ${st.total}` : "";
    if (st.running) {
      txPoll = setTimeout(async () => {
        const r = await get("tex/job", { id: st.job });
        if (r.ok) thumbStatus(r.data, seq);
      }, 700);
    }
  }

  const visible = new Set();
  const io = new IntersectionObserver((entries) => {
    for (const e of entries) {
      const i = Number(e.target.dataset.index);
      if (e.isIntersecting) { visible.add(i); showThumb(i); } else visible.delete(i);
    }
  }, { root: null, rootMargin: "200px" });

  function tileOf(i) { return txMain.querySelector(`.cr-tile[data-index="${i}"]`); }

  function showThumb(i) {
    const tile = tileOf(i);
    if (!tile || !tx.ready.has(i) || !visible.has(i)) return;
    const img = tile.querySelector("img");
    if (img.dataset.loaded) return;
    img.dataset.loaded = "1";
    img.src = C + "tex/picture?" + new URLSearchParams({ path: tx.pack.path, i, kind: "thumb" });
  }

  function failThumb(i) {
    const tile = tileOf(i);
    if (tile) tile.querySelector(".cr-thumb").classList.add("none");
  }

  function shownEntries() {
    const q = tx.search.toLowerCase();
    return tx.pack.entries.filter((e) => (tx.surface || !e.surface) && (!q || e.name.toLowerCase().includes(q)));
  }

  function renderMain() {
    if (tx.tool === "schedule") return renderSchedule();
    if (tx.tool === "list") return renderUniList();
    if (tx.tool === "builder") return renderBuilder();
    if (tx.tool === "player") { txSide.hidden = true; const { league, team, slot } = slotPacks(); return window.PlayerView.render(txMain, { league, team, slot, catalog: tx.catalog.uniforms }); }
    if (!tx.pack) {
      put(txMain, h("div", { class: "panel-head" }, h("h2", { class: "panel-h" }, "TEXTURES")),
        h("p", { class: "lib-hint" }, "Pick a pack on the left to see its textures."));
      return;
    }
    const p = tx.pack;
    const search = h("input", { class: "code-search", type: "search", placeholder: "Find a texture", value: tx.search, spellcheck: "false" });
    const surf = h("input", { type: "checkbox", id: "cr-surface", checked: tx.surface });
    const grid = h("div", { class: "cr-grid" });
    const count = h("span", { class: "panel-count" });
    const fill = () => {
      const shown = shownEntries();
      io.disconnect(); visible.clear();
      put(grid, ...shown.map(tile));
      for (const el of grid.children) io.observe(el);
      const hidden = p.entries.filter((e) => e.surface).length;
      count.textContent = `${shown.length} SHOWN` + (!tx.surface && hidden ? ` · ${hidden} SURFACE MAPS HIDDEN` : "");
    };
    search.addEventListener("input", () => { tx.search = search.value; fill(); });
    surf.addEventListener("change", () => { tx.surface = surf.checked; fill(); });
    put(txMain, 
      h("div", { class: "panel-head" }, h("h2", { class: "panel-h" }, p.label || p.name), count),
      h("p", { class: "lib-hint" }, p.path + (p.changed_by_mods ? " · a mod changes this pack in your game; these are the originals" : "")),
      h("div", { class: "cr-bar" }, search,
        h("div", { class: "field check" }, surf, h("label", { for: "cr-surface" }, "Show surface maps")),
        btn("EXPORT ALL SHOWN", "ghost", () => exportPack(shownEntries().map((e) => e.index)), "Saves every texture shown here as a PNG (lighting textures as EXR)."),
        btn("EXPORT THE WHOLE PACK", "ghost", () => exportPack(null), "Saves every texture of this pack as a PNG (lighting textures as EXR).")),
      h("p", { class: "field-hint cr-pad", id: "cr-tex-progress" }),
      grid);
    fill();
  }

  function tile(e) {
    const img = h("img", { alt: "", loading: "lazy" });
    const el = h("button", { class: "cr-tile" + (tx.picked === e.index ? " on" : ""), type: "button", "data-index": e.index,
      title: `${e.name} · ${e.width}x${e.height} · ${e.format}`, onclick: () => pickTexture(e.index) },
    h("div", { class: "cr-thumb" + (String(e.index) in tx.failed ? " none" : "") }, img),
    h("span", { class: "cr-tile-name" }, e.name),
    h("span", { class: "cr-tile-sub" }, `${e.width}x${e.height}`, e.in_mod ? h("b", { class: "cr-mine" }, " IN MY MOD") : null,
      !e.writable && !e.light ? h("i", {}, " export only") : null));
    return el;
  }

  async function exportPack(indices) {
    if (indices && !indices.length) { toast("No texture is shown to export.", true); return; }
    const r = await post("tex/export", { path: tx.pack.path, indices });
    if (!r.ok) { toast(r.data.error, true); return; }
    toast("Exporting …");
    try {
      const st = await waitJob(r.data);
      const bad = Object.keys(st.failed || {}).length;
      exportsDone(`Saved ${st.total - bad} of ${st.total} textures in ${st.folder}.`);
    } catch (err) { toast(err.message, true); }
  }

  // ---- inspector ---------------------------------------------------------------------------------------------------
  function pickTexture(i) {
    tx.picked = i;
    for (const t of txMain.querySelectorAll(".cr-tile")) t.classList.toggle("on", Number(t.dataset.index) === i);
    const e = tx.pack.entries.find((x) => x.index === i);
    tx.layer = e && e.light && e.layers_in_mod.length ? e.layers_in_mod[0] : 1;
    tx.view = e && e.in_mod ? "mine" : "original";
    tx.zoom = 0;
    renderSide();
  }

  function renderSide() {
    if (tx.tool !== "grid") { txSide.hidden = true; return; }
    txSide.hidden = false;
    const e = tx.pack && tx.pack.entries.find((x) => x.index === tx.picked);
    if (!e) {
      put(txSide, h("p", { class: "panel-note" }, tx.pack ? "Pick a texture to see it, export it or replace it." : ""),
        tx.pack ? savingLine(tx.pack.saving, reloadPack) : null);
      return;
    }
    // ON A BAT: a bat's colour texture on the BATS tab (batview.js loaded)
    const onBat = tx.kind === "bats" && !!window.BatView && /-color$/i.test(e.name) && (e.drawable || e.in_mod);
    if (tx.view === "bat" && !onBat) tx.view = e.in_mod ? "mine" : "original";
    // a stadium's lighting texture: an EXR per layer, drawn toned; mineHere: the mod has a picture for the layer shown
    const layer = e.light ? tx.layer || 1 : null;
    const mineHere = e.light ? e.layers_in_mod.includes(layer) : e.in_mod;
    if (tx.view === "mine" && !mineHere) tx.view = "original";
    const stage = h("div", { class: "cr-stage" + (tx.view === "bat" ? " bat" : "") });
    const img = h("img", { class: "cr-big", alt: e.name, draggable: "false" });
    stage.append(img);
    const note = h("p", { class: "field-hint" });
    const showView = async () => {
      img.removeAttribute("src");
      img.style.width = "";
      if (tx.view === "bat") {   // ON A BAT (batview.js): the mod's picture when it has one, else the game's
        let src;
        if (e.in_mod) src = C + "tex/mine?" + new URLSearchParams({ path: tx.pack.path, name: e.name, t: Date.now() });
        else {
          note.textContent = "Drawing …";
          const r = await post("tex/picture", { path: tx.pack.path, index: e.index, kind: "full" });
          if (!r.ok) { note.textContent = r.data.error; return; }
          try { await waitJob(r.data); } catch (err) { note.textContent = err.message; return; }
          if (tx.picked !== e.index || tx.view !== "bat") return;
          const failed = (r.data.failed || {})[e.index];
          if (failed) { note.textContent = failed; return; }
          src = C + "tex/picture?" + new URLSearchParams({ path: tx.pack.path, i: e.index, kind: "full" });
        }
        const whose = e.in_mod ? "Your picture" : "The game's picture";
        BatView.render(stage, { name: e.name, src, onNote: (t) => { note.textContent = t ? `${whose} on the game's bat. ${t}` : ""; } });
        return;
      }
      if (tx.view === "mine" && !e.light) {
        img.src = C + "tex/mine?" + new URLSearchParams({ path: tx.pack.path, name: e.name, t: Date.now() });
        note.textContent = "Your picture, as it goes into the game.";
      } else if (!e.drawable) {
        note.textContent = "The manager can't draw this texture's format; EXPORT PNG saves the game's own copy of it.";
      } else {
        const kind = e.light ? (tx.view === "mine" ? "mine" : "layer") + layer : tx.pack.uniform && !tx.alpha ? "rgb" : "full";
        note.textContent = "Drawing …";
        const r = await post("tex/picture", { path: tx.pack.path, index: e.index, kind, name: e.name });
        if (!r.ok) { note.textContent = r.data.error; return; }
        try { await waitJob(r.data); } catch (err) { note.textContent = err.message; return; }
        if (tx.picked !== e.index || !img.isConnected) return;
        const failed = (r.data.failed || {})[e.index];
        if (failed) { note.textContent = failed; return; }
        img.src = C + "tex/picture?" + new URLSearchParams({ path: tx.pack.path, i: e.index, kind, t: tx.view === "mine" ? Date.now() : 0 });
        note.textContent = e.light ? "Brightened or dimmed so you can see it; the EXR holds the real light." : tx.pack.uniform ? (tx.alpha ? "With its mask as see-through." : "Colour only (uniforms keep a mask in the alpha).") : "";
      }
    };
    // zoom 0: the whole picture fits; 1, 2, 4, 8: that many screen pixels a texel
    const size = () => {
      if (!img.naturalWidth) return;
      img.style.width = tx.zoom ? img.naturalWidth * tx.zoom + "px" : "100%";
      img.classList.toggle("px", tx.zoom > 1);
    };
    img.addEventListener("load", size);
    const zoom = h("input", { type: "range", min: "0", max: "4", step: "1",
      value: String(tx.zoom ? Math.log2(tx.zoom) + 1 : 0), "aria-label": "Zoom", title: "Left: the whole picture; right: up to 8x" });
    zoom.addEventListener("input", () => {
      tx.zoom = Number(zoom.value) ? 2 ** (Number(zoom.value) - 1) : 0;
      size();
    });
    let drag = null;
    stage.addEventListener("mousedown", (ev) => { drag = { x: ev.clientX, y: ev.clientY, l: stage.scrollLeft, t: stage.scrollTop }; });
    stage.addEventListener("mouseup", () => { drag = null; });
    stage.addEventListener("mouseleave", () => { drag = null; });
    stage.addEventListener("mousemove", (ev) => {
      if (!drag) return;
      stage.scrollLeft = drag.l - (ev.clientX - drag.x);
      stage.scrollTop = drag.t - (ev.clientY - drag.y);
    });
    stage.addEventListener("dragover", (ev) => { ev.preventDefault(); stage.classList.add("drop"); });
    stage.addEventListener("dragleave", () => stage.classList.remove("drop"));
    stage.addEventListener("drop", (ev) => {
      ev.preventDefault(); stage.classList.remove("drop");
      const file = ev.dataTransfer.files[0];
      if (file) replaceTexture(e, file);
    });
    const views = h("div", { class: "pick-tabs" },
      h("button", { class: "pill small" + (tx.view === "original" ? " active" : ""), type: "button",
        onclick: () => { tx.view = "original"; renderSide(); } }, "ORIGINAL"),
      h("button", { class: "pill small" + (tx.view === "mine" ? " active" : ""), type: "button", disabled: !mineHere,
        title: mineHere ? null : `Your mod has no picture for this ${e.layers > 1 && e.light ? "layer" : "texture"} yet.`,
        onclick: () => { tx.view = "mine"; renderSide(); } }, "IN MY MOD"),
      onBat ? h("button", { class: "pill small" + (tx.view === "bat" ? " active" : ""), type: "button",
        title: "Shows the texture on the game's bat in 3D.",
        onclick: () => { tx.view = "bat"; renderSide(); } }, "ON A BAT") : null);
    const alpha = tx.pack.uniform && tx.view === "original" ? h("div", { class: "field check" },
      h("input", { type: "checkbox", id: "cr-alpha", checked: !!tx.alpha, onchange: (ev) => { tx.alpha = ev.target.checked; renderSide(); } }),
      h("label", { for: "cr-alpha" }, "Show the mask")) : null;
    const layers = e.light && e.layers > 1 ? h("div", { class: "pick-tabs" }, ...Array.from({ length: e.layers }, (_, k) =>
      h("button", { class: "pill small" + (layer === k + 1 ? " active" : ""), type: "button",
        onclick: () => { tx.layer = k + 1; renderSide(); } }, `LAYER ${k + 1}`))) : null;
    put(txSide, 
      h("h3", { class: "card-title cr-title" }, e.name),
      h("p", { class: "panel-note" }, `${e.width}x${e.height} · ${e.format} · ${e.mips} mip${e.mips === 1 ? "" : "s"}`),
      views, layers, alpha,
      tx.view === "bat" ? null : h("div", { class: "cr-zoom" }, h("span", {}, "ZOOM"), zoom),
      stage, note,
      e.writable || e.light ? null : h("p", { class: "cr-badge warn" }, "The manager can't write this format yet: export only."),
      h("div", { class: "cr-actions" },
        btn(e.light ? "EXPORT EXR" : "EXPORT PNG", "ghost", () => exportPack([e.index]),
          e.light ? "Saves each layer as an EXR you can edit, and as a PNG that is only for looking." : tx.pack.uniform ? "Saves this texture as a PNG, and its mask as _mask.png." : "Saves this texture as a PNG."),
        e.light ? btn("REPLACE WITH EXR", "mint", () => replaceTexture(e),
          "Puts an EXR you pick (or drop on the picture) into your mod in place of the layer shown.") : null,
        e.writable ? btn("REPLACE WITH PNG", "mint", () => replaceTexture(e),
          "Puts a picture you pick (or drop on the picture) into your mod in place of this texture.") : null,
        mineHere ? btn("PUT BACK THE ORIGINAL", "ghost danger", () => putBack(e), "Takes your picture of this texture out of your mod.") : null),
      e.writable ? h("p", { class: "field-hint" }, `Same size, or exactly 2, 4 or 8 times larger for a sharper texture; any other size is fitted to ${e.width}x${e.height}.`) : null,
      e.light ? h("p", { class: "field-hint" }, `The EXR must be exactly ${e.width}x${e.height}.`) : null,
      savingLine(tx.pack.saving, reloadPack));
    showView();
  }

  async function replaceTexture(e, fileArg) {
    const layer = e.light ? tx.layer || 1 : null;
    const file = fileArg || await pickFile(e.light ? ".exr" : "image/png,image/jpeg,image/webp");
    if (!file) return;
    try {
      const up = await upload(file, !e.light);
      const r = await post("tex/replace", { path: tx.pack.path, name: e.name, upload: up, layer });
      if (!r.ok) throw new Error(r.data.error);
      wrote(r.data, e.name);
      tx.view = "mine";
      await reloadPack();
    } catch (err) { toast(err.message, true); }
  }

  async function putBack(e) {
    if (!await confirmDialog(`Takes your picture of ${e.name} out of your mod; the game's own texture comes back at your next Play.`, "PUT BACK THE ORIGINAL")) return;
    const r = await post("tex/put-back", { path: tx.pack.path, name: e.name, layer: e.light ? tx.layer || 1 : null });
    if (!r.ok) { toast(r.data.error, true); return; }
    tx.view = "original";
    await reloadPack();
  }

  async function openPackFromFiles(path, index) {
    location.hash = "#textures";
    const up = path.toUpperCase();
    const kind = up.startsWith("NSW/UNIFORMS") ? "uniforms" : up.startsWith("NSW/STADIUMS/") ? "stadiums"
      : up.startsWith("NSW/UI/") ? "menus" : up.startsWith("NSW/OBJECTS/") && up.split("/").pop().includes("BAT") ? "bats" : tx.kind;
    tx.kind = kind;
    renderTabs();
    await loadCatalog();
    await openPack(path);
    if (Number.isInteger(index) && tx.pack && tx.pack.entries.some((e) => e.index === index)) pickTexture(index);   // 3D STADIUMS
  }

  // ---- uniform schedule ------------------------------------------------------------------------------------------
  const uni = { data: null, team: null, dirty: false, changes: {} };
  async function loadUniforms(force) {
    if (uni.data && !force) return uni.data;
    const r = await get("uniforms");
    if (!r.ok) throw new Error(r.data.error);
    uni.data = r.data; uni.dirty = false; uni.changes = {};
    return uni.data;
  }

  const DAYS = ["S", "M", "T", "W", "T", "F", "S"];
  const DAY_NAMES = ["Sunday", "Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday"];
  const dateText = (v) => (v ? `${Math.floor(v / 100)}/${v % 100}` : "");
  const dateValue = (t) => {
    t = t.trim();
    if (!t) return 0;
    const m = /^(\d{1,2})\s*[/.-]\s*(\d{1,2})$/.exec(t);
    return m ? Number(m[1]) * 100 + Number(m[2]) : NaN;
  };

  function teamPicker(onchange) {
    const d = uni.data;
    const teams = Object.entries(d.teams).sort((a, b) => a[1].localeCompare(b[1]));
    if (uni.team === null && teams.length) {   // the team picked on the left, else the first
      const here = teams.find(([, abb]) => abb === tx.team);
      uni.team = (here || teams[0])[0];
    }
    return sel("TEAM", teams.map(([id, abb]) => [id, abb]), uni.team, (v) => { uni.team = v; onchange(); });
  }

  function uniName(id) {
    const u = uni.data.uniforms.find((x) => x.id === id);
    return u ? `${u.dpy_name} (${u.assetname})` : `#${id}`;
  }

  async function renderSchedule() {
    txSide.hidden = true;
    put(txMain, h("p", { class: "panel-note cr-pad" }, "Reading the schedule …"));
    let d;
    try { d = await loadUniforms(); } catch (err) { put(txMain, h("div", { class: "state-error" }, err.message)); return; }
    if (tx.tool !== "schedule") return;
    const picker = teamPicker(() => renderSchedule());
    const abb = () => d.teams[uni.team];
    const teamUnis = () => d.uniforms.filter((u) => (u.gameid === null || u.gameid === undefined
      ? u.teamabb === abb() : String(u.gameid) === String(uni.team)));
    const body = h("div", { class: "cr-rules" });
    const idSel = (rule, key) => {
      const ids = new Set(teamUnis().map((u) => u.id));
      ids.add(rule[key]);
      return h("select", { onchange: (ev) => { rule[key] = Number(ev.target.value); dirty(); } },
        [...ids].map((id) => h("option", { value: id, selected: id === rule[key] }, uniName(id))));
    };
    const num = (rule, key, min, max) => h("input", { type: "number", min, max, value: rule[key], class: "cr-num",
      onchange: (ev) => { rule[key] = Number(ev.target.value); dirty(); } });
    const dirty = () => { uni.dirty = true; saveBtn.disabled = false; };
    const fill = () => {
      const rows = d.rules.map((r, i) => [r, i]).filter(([r]) => String(r.teamid) === String(uni.team));
      put(body, ...rows.map(([r, i]) => h("div", { class: "cr-rule" },
        h("div", { class: "cr-rule-line" },
          h("select", { onchange: (ev) => { r.homeOrAway = Number(ev.target.value); dirty(); } },
            h("option", { value: 1, selected: r.homeOrAway === 1 }, "Home"), h("option", { value: 0, selected: r.homeOrAway === 0 }, "Road")),
          h("label", {}, "Jersey"), idSel(r, "uni_id"), h("label", {}, "Pants"), idSel(r, "pants_id"),
          h("label", {}, "Cap"), idSel(r, "cap_id")),
        h("div", { class: "cr-rule-line" },
          h("span", { class: "cr-days" }, DAYS.map((dn, k) => h("button", { type: "button", title: DAY_NAMES[k],
            class: "cr-day" + (r.dayOfWeekMask & (1 << k) ? " on" : ""),
            onclick: (ev) => { r.dayOfWeekMask ^= 1 << k; ev.target.classList.toggle("on"); dirty(); } }, dn))),
          h("select", { onchange: (ev) => { r.dayOrNight = Number(ev.target.value); dirty(); } },
            [[0, "Day or night"], [1, "Day"], [2, "Night"]].map(([v, t]) => h("option", { value: v, selected: r.dayOrNight === v }, t))),
          h("label", {}, "From"), h("input", { type: "text", class: "cr-date", placeholder: "any", value: dateText(r.date_start),
            title: "Month/day, like 7/4; empty for any day", onchange: (ev) => { r.date_start = dateValue(ev.target.value); dirty(); } }),
          h("label", {}, "to"), h("input", { type: "text", class: "cr-date", placeholder: "any", value: dateText(r.date_stop),
            onchange: (ev) => { r.date_stop = dateValue(ev.target.value); dirty(); } }),
          h("label", {}, "Chance %"), num(r, "percentage", 0, 100)),
        h("div", { class: "cr-rule-line" },
          h("input", { type: "text", class: "cr-note", value: r.comment || "", placeholder: "Note", maxlength: 200,
            onchange: (ev) => { r.comment = ev.target.value; dirty(); } }),
          btn("DUPLICATE", "ghost", () => { d.rules.splice(i + 1, 0, JSON.parse(JSON.stringify(r))); dirty(); fill(); }),
          btn("DELETE", "ghost danger", () => { d.rules.splice(i, 1); dirty(); fill(); })))));
      if (!rows.length) body.append(h("p", { class: "field-hint cr-pad" }, "This team has no rules; the game picks its uniforms itself."));
    };
    const addRule = () => {
      const u = teamUnis()[0];
      const id = u ? u.id : 0;
      d.rules.push({ teamid: Number(uni.team), uni_id: id, pants_id: id, cap_id: id, homeOrAway: 1, percentage: 100,
        dayOfWeekMask: 127, dayOrNight: 0, date_start: 0, date_stop: 0, comment: "" });
      dirty(); fill();
    };
    const saveBtn = btn("SAVE TO MY MOD", "mint", async () => {
      const r = await post("uniforms/rules", { rules: d.rules });
      if (!r.ok) { toast(r.data.error, true); return; }
      toast(r.data.kept ? `The schedule is saved in ${r.data.mod}. ` + (r.data.mod_on === false
        ? `${r.data.mod} is switched off, so it goes into the game once you switch it on.` : "It goes into the game at your next Play.")
        : "The schedule is the same as the game's, so your mod keeps no copy of it.");
      await loadUniforms(true); renderSchedule();
    });
    saveBtn.disabled = !uni.dirty;
    put(txMain, 
      h("div", { class: "panel-head" }, h("h2", { class: "panel-h" }, "UNIFORM SCHEDULE"),
        h("span", { class: "panel-count" }, d.from_mod.rules ? "FROM YOUR MOD" : "THE GAME'S")),
      h("p", { class: "lib-hint" }, "When a team wears which uniform: home or road, which days, day or night, a date window and a chance."),
      h("div", { class: "cr-bar" }, picker, btn("ADD A RULE", "ghost", addRule), saveBtn,
        d.from_mod.rules ? btn("BACK TO DEFAULT", "ghost danger", () => backToDefault("rules"), "Takes your mod's schedule out; the game's own comes back.") : null),
      savingLine(d.saving, () => { loadUniforms(true).then(renderSchedule); }),
      body);
    fill();
  }

  async function backToDefault(which) {
    const name = uni.data && uni.data.saving ? uni.data.saving.name : "your mod";
    if (!await confirmDialog(`Takes the ${which === "rules" ? "uniform schedule" : "uniform list"} out of ${name}; the game's own comes back at your next Play.`, "BACK TO DEFAULT")) return;
    const r = await post("uniforms/default", { which });
    if (!r.ok) { toast(r.data.error, true); return; }
    await loadUniforms(true);
    renderMain();
  }

  // ---- uniform list --------------------------------------------------------------------------------------------
  async function renderUniList() {
    txSide.hidden = true;
    put(txMain, h("p", { class: "panel-note cr-pad" }, "Reading the uniform list …"));
    let d;
    try { d = await loadUniforms(); } catch (err) { put(txMain, h("div", { class: "state-error" }, err.message)); return; }
    if (tx.tool !== "list") return;
    const abbs = [...new Set(d.uniforms.map((u) => u.teamabb))].sort();
    if (!uni.abb || !abbs.includes(uni.abb)) uni.abb = abbs.includes(tx.team) ? tx.team : abbs[0];
    const abb = uni.abb;
    const picker = sel("TEAM", abbs.map((x) => [x, x]), abb, (v) => { uni.abb = v; renderUniList(); });
    const change = (u, key, value) => {
      uni.changes[u.id] = Object.assign(uni.changes[u.id] || { id: u.id }, { [key]: value });
      u[key] = value;
      saveBtn.disabled = false;
    };
    const rows = d.uniforms.filter((u) => !abb || u.teamabb === abb).map((u) => h("div", { class: "cr-uni" },
      h("input", { type: "text", value: u.dpy_name, maxlength: 64, "aria-label": "Name",
        onchange: (ev) => change(u, "dpy_name", ev.target.value) }),
      h("span", { class: "cr-row-sub" }, `${u.assetname} · #${u.id}`),
      h("label", { class: "cr-check" }, h("input", { type: "checkbox", checked: !u.hideInFE,
        onchange: (ev) => change(u, "hideInFE", ev.target.checked ? 0 : 1) }), "In menus"),
      h("label", { class: "cr-check" }, h("input", { type: "checkbox", checked: u.unitype === 2,
        onchange: (ev) => change(u, "unitype", ev.target.checked ? 2 : (u.original_unitype === 2 ? 1 : u.original_unitype)) }),
      "City Connect look")));
    const saveBtn = btn("SAVE TO MY MOD", "mint", async () => {
      const r = await post("uniforms/list", { changes: Object.values(uni.changes) });
      if (!r.ok) { toast(r.data.error, true); return; }
      toast(r.data.kept ? `The uniform list is saved in ${r.data.mod}. ` + (r.data.mod_on === false
        ? `${r.data.mod} is switched off, so it goes into the game once you switch it on.` : "It goes into the game at your next Play.")
        : "The list is the same as the game's, so your mod keeps no copy of it.");
      await loadUniforms(true); renderUniList();
    });
    saveBtn.disabled = !Object.keys(uni.changes).length;
    put(txMain, 
      h("div", { class: "panel-head" }, h("h2", { class: "panel-h" }, "UNIFORM LIST"),
        h("span", { class: "panel-count" }, d.from_mod.list ? "FROM YOUR MOD" : "THE GAME'S")),
      h("p", { class: "lib-hint" }, "Each uniform's name, whether you can pick it in the menus, and whether it gets the City Connect look."),
      h("div", { class: "cr-bar" }, picker, saveBtn,
        d.from_mod.list ? btn("BACK TO DEFAULT", "ghost danger", () => backToDefault("list"), "Takes your mod's uniform list out; the game's own comes back.") : null),
      savingLine(d.saving, () => { loadUniforms(true).then(renderUniList); }),
      h("div", { class: "cr-rules" }, rows));
  }

  // ---- jersey builder ------------------------------------------------------------------------------------------------
  const PARTS = [["UNIFORM.TEX", "jersey-color", "Jersey"], ["UNIFORM.TEX", "sleeves-color", "Sleeves"],
    ["UNIFORM.TEX", "tshirt-color", "Undershirt"], ["UNIFORM.TEX", "longsleeves-color", "Long sleeves"],
    ["PANTS.TEX", "pants-color", "Pants"], ["PANTS.TEX", "highsocks-color", "Socks"],
    ["PANTS.TEX", "stirrupsocks-color", "Stirrup socks"], ["CAPHELMET.TEX", "cap-color", "Cap"],
    ["CAPHELMET.TEX", "helmet-color", "Helmet"], ["CAPHELMET.TEX", "helmetnew-color", "Helmet (new)"]];
  const jb = { slotKey: null, parts: [], part: null, base: null, scale: 1, ops: [], logos: [], tool: "swap", tol: 40, busy: false };

  async function renderBuilder() {
    txSide.hidden = true;
    const { team, slot } = slotPacks();
    if (!slot) { put(txMain, h("p", { class: "panel-note cr-pad" }, "Pick a uniform on the left first.")); return; }
    const key = `${tx.league}/${team.name}/${slot.name}`;
    if (jb.slotKey !== key) {
      jb.slotKey = key; jb.parts = []; jb.part = null; jb.base = null; jb.ops = []; jb.logos = [];
      put(txMain, h("p", { class: "panel-note cr-pad" }, "Looking for this uniform's parts …"));
      for (const p of slot.packs) {
        const r = await get("tex/pack", { path: p.path });
        if (!r.ok) continue;
        for (const [packName, tex, label] of PARTS) {
          if (p.name.toUpperCase() !== packName) continue;
          const e = r.data.entries.find((x) => x.name.toLowerCase() === tex && x.writable && x.width >= 16);
          if (e) jb.parts.push({ label, path: p.path, entry: e, saving: r.data.saving });
        }
      }
      if (jb.slotKey !== key || tx.tool !== "builder") return;
      const order = PARTS.map((x) => x[2]);
      jb.parts.sort((a, b) => order.indexOf(a.label) - order.indexOf(b.label));
    }
    const partBtns = jb.parts.map((p) => h("button", { class: "pill small" + (jb.part === p ? " active" : ""), type: "button",
      onclick: () => loadPart(p) }, p.label.toUpperCase()));
    put(txMain, 
      h("div", { class: "panel-head" }, h("h2", { class: "panel-h" }, "JERSEY BUILDER"),
        h("span", { class: "panel-count" }, `${team.label} · ${slot.label}`)),
      h("p", { class: "lib-hint" }, "Pick a part, then change its colours, add pinstripes or logos, or take old lettering off. It is saved as a picture in your mod."),
      h("div", { class: "pick-tabs cr-tabs" }, partBtns.length ? partBtns : h("p", { class: "field-hint" }, "This uniform has no parts the builder can change.")),
      h("div", { id: "cr-jb" }));
    if (jb.part) drawBuilder();
  }

  function loadImage(src) {
    return new Promise((resolve, reject) => {
      const img = new Image();
      img.onload = () => resolve(img);
      img.onerror = () => reject(new Error("The picture could not be loaded."));
      img.src = src;
    });
  }

  async function picturePng(path, index, kind) {
    const r = await post("tex/picture", { path, index, kind });
    if (!r.ok) throw new Error(r.data.error);
    const st = await waitJob(r.data);
    if ((st.failed || {})[index]) throw new Error(st.failed[index]);
    return loadImage(C + "tex/picture?" + new URLSearchParams({ path, i: index, kind }));
  }

  async function loadPart(p) {
    jb.part = p; jb.base = null; jb.ops = []; jb.logos = [];
    renderBuilder();
    const box = $("cr-jb");
    put(box, h("p", { class: "panel-note cr-pad" }, "Drawing the part …"));
    try {
      const [rgb, mask] = await Promise.all([picturePng(p.path, p.entry.index, "rgb"), picturePng(p.path, p.entry.index, "mask")]);
      if (jb.part !== p) return;
      const w = rgb.naturalWidth, hgt = rgb.naturalHeight;
      const c = h("canvas", { width: w, height: hgt }).getContext("2d", { willReadFrequently: true });
      c.drawImage(rgb, 0, 0);
      const colour = c.getImageData(0, 0, w, hgt).data;
      c.drawImage(mask, 0, 0);
      const m = c.getImageData(0, 0, w, hgt).data;
      const alpha = new Uint8Array(w * hgt);
      for (let i = 0; i < alpha.length; i++) alpha[i] = m[i * 4];
      jb.base = { w, h: hgt, colour: new Uint8ClampedArray(colour), alpha };
      drawBuilder();
    } catch (err) { put(box, h("div", { class: "state-error" }, err.message)); }
  }

  /** The most common colours of a picture: [{rgb: [r,g,b], count}] (5 bits a channel). */
  function palette(px, n) {
    const counts = new Map();
    for (let i = 0; i < px.length; i += 4 * 3) {
      const k = (px[i] >> 3) << 10 | (px[i + 1] >> 3) << 5 | (px[i + 2] >> 3);
      const v = counts.get(k);
      if (v) { v[0]++; v[1] += px[i]; v[2] += px[i + 1]; v[3] += px[i + 2]; } else counts.set(k, [1, px[i], px[i + 1], px[i + 2]]);
    }
    const top = [...counts.values()].sort((a, b) => b[0] - a[0]);
    const out = [];
    for (const v of top) {
      const rgb = [v[1] / v[0], v[2] / v[0], v[3] / v[0]].map(Math.round);
      if (out.some((o) => Math.max(...o.rgb.map((c, j) => Math.abs(c - rgb[j]))) < 24)) continue;
      out.push({ rgb, count: v[0] });
      if (out.length >= n) break;
    }
    return out;
  }

  const hex = (rgb) => "#" + rgb.map((c) => c.toString(16).padStart(2, "0")).join("");
  const unhex = (s) => [1, 3, 5].map((i) => parseInt(s.slice(i, i + 2), 16));

  /** The part with every change, at `scale` times the game's size: {w, h, colour (RGBA, alpha 255), alpha}. */
  function render(scale) {
    const b = jb.base;
    const W = b.w * scale, H = b.h * scale;
    const cv = h("canvas", { width: W, height: H });
    const c = cv.getContext("2d", { willReadFrequently: true });
    const src = h("canvas", { width: b.w, height: b.h });
    src.getContext("2d").putImageData(new ImageData(new Uint8ClampedArray(b.colour), b.w, b.h), 0, 0);
    c.imageSmoothingEnabled = true;
    c.imageSmoothingQuality = "high";
    c.drawImage(src, 0, 0, W, H);
    const img = c.getImageData(0, 0, W, H);
    const px = img.data;
    const alpha = new Uint8Array(W * H);
    for (let y = 0; y < H; y++) {
      const row = Math.floor(y / scale) * b.w;
      for (let x = 0; x < W; x++) alpha[y * W + x] = b.alpha[row + Math.floor(x / scale)];
    }
    const fabric = () => palette(px, 1)[0].rgb;
    const near = (i, rgb, tol) => Math.max(Math.abs(px[i] - rgb[0]), Math.abs(px[i + 1] - rgb[1]), Math.abs(px[i + 2] - rgb[2])) / tol;
    for (const op of jb.ops) {
      if (op.kind === "swap") {
        const d = [0, 1, 2].map((j) => op.to[j] - op.from[j]);
        for (let i = 0; i < px.length; i += 4) {
          const t = near(i, op.from, op.tol);
          if (t >= 1) continue;
          const w = Math.min(1, (1 - t) * 2);   // the colour itself moves all the way; its soft edges part way
          px[i] += d[0] * w; px[i + 1] += d[1] * w; px[i + 2] += d[2] * w;
        }
      } else if (op.kind === "stripes") {
        const base = fabric();
        const gap = Math.max(2, op.gap * scale), width = Math.max(1, op.width * scale);
        for (let y = 0; y < H; y++) {
          for (let x = 0; x < W; x++) {
            if ((x + op.offset * scale) % gap >= width) continue;
            const i = (y * W + x) * 4;
            if (near(i, base, 48) >= 1) continue;
            px[i] = op.colour[0]; px[i + 1] = op.colour[1]; px[i + 2] = op.colour[2];
          }
        }
      } else if (op.kind === "erase") {
        const base = fabric();
        let fa = 255;
        { // the fabric's own mask value: the most common alpha where the fabric colour is
          const counts = new Uint32Array(256);
          for (let i = 0; i < alpha.length; i += 7) if (near(i * 4, base, 24) < 1) counts[alpha[i]]++;
          fa = counts.indexOf(Math.max(...counts));
        }
        const x0 = Math.round(Math.min(op.x0, op.x1) * W), x1 = Math.round(Math.max(op.x0, op.x1) * W);
        const y0 = Math.round(Math.min(op.y0, op.y1) * H), y1 = Math.round(Math.max(op.y0, op.y1) * H);
        for (let y = Math.max(0, y0); y < Math.min(H, y1); y++) {
          for (let x = Math.max(0, x0); x < Math.min(W, x1); x++) {
            const i = (y * W + x) * 4;
            px[i] = base[0]; px[i + 1] = base[1]; px[i + 2] = base[2];
            alpha[y * W + x] = fa;
          }
        }
      }
    }
    c.putImageData(img, 0, 0);
    for (const logo of jb.logos) {
      const lw = logo.w * W, lh = lw * logo.img.naturalHeight / logo.img.naturalWidth;
      c.drawImage(logo.img, logo.x * W - lw / 2, logo.y * H - lh / 2, lw, lh);
    }
    const out = c.getImageData(0, 0, W, H).data;
    for (let i = 3; i < out.length; i += 4) out[i] = 255;
    return { w: W, h: H, colour: out, alpha, canvas: cv };
  }

  function drawBuilder() {
    const box = $("cr-jb");
    if (!box || !jb.base) return;
    const view = render(1);
    const cv = view.canvas;
    cv.className = "cr-jb-canvas";
    const swatches = palette(jb.base.colour, 8).map((p) => {
      const pick = h("input", { type: "color", value: hex(p.rgb), title: "Click to change this colour everywhere on the part" });
      pick.addEventListener("change", () => {
        jb.ops.push({ kind: "swap", from: p.rgb, to: unhex(pick.value), tol: jb.tol });
        drawBuilder();
      });
      return h("label", { class: "cr-swatch", style: { background: hex(p.rgb) } }, pick);
    });
    const stripeColour = h("input", { type: "color", value: "#1c2841" });
    const stripeWidth = h("input", { type: "number", min: 1, max: 32, value: 2, class: "cr-num" });
    const stripeGap = h("input", { type: "number", min: 4, max: 256, value: 24, class: "cr-num" });
    const tol = h("input", { type: "range", min: 8, max: 120, value: jb.tol, onchange: (ev) => { jb.tol = Number(ev.target.value); } });
    const scaleSel = h("select", { onchange: (ev) => { jb.scale = Number(ev.target.value); } },
      [[1, "Game size"], [2, "2x (sharper)"], [4, "4x (sharpest)"]].map(([v, t]) => h("option", { value: v, selected: jb.scale === v }, t)));
    // canvas: drag a box to take lettering off, or drag a logo to move it
    let drag = null;
    const at = (ev) => { const r = cv.getBoundingClientRect(); return [(ev.clientX - r.left) / r.width, (ev.clientY - r.top) / r.height]; };
    cv.addEventListener("mousedown", (ev) => {
      const [x, y] = at(ev);
      const logo = [...jb.logos].reverse().find((l) => {
        const hw = l.w / 2, hh = l.w * l.img.naturalHeight / l.img.naturalWidth * cv.width / cv.height / 2;
        return Math.abs(x - l.x) < hw && Math.abs(y - l.y) < hh;
      });
      drag = logo ? { logo, dx: x - logo.x, dy: y - logo.y } : jb.tool === "erase" ? { x0: x, y0: y } : null;
    });
    cv.addEventListener("mousemove", (ev) => {
      if (!drag) return;
      const [x, y] = at(ev);
      if (drag.logo) { drag.logo.x = x - drag.dx; drag.logo.y = y - drag.dy; drag.moved = true; } else { drag.x1 = x; drag.y1 = y; }
      const ctx = cv.getContext("2d");
      ctx.putImageData(new ImageData(new Uint8ClampedArray(view.colour), view.w, view.h), 0, 0);
      if (drag.logo) {
        drawBuilderSoon();
      } else {
        ctx.strokeStyle = "#ff3"; ctx.lineWidth = Math.max(1, cv.width / 400);
        ctx.strokeRect(drag.x0 * cv.width, drag.y0 * cv.height, (x - drag.x0) * cv.width, (y - drag.y0) * cv.height);
      }
    });
    cv.addEventListener("mouseup", () => {
      if (drag && !drag.logo && drag.x1 !== undefined) {
        jb.ops.push({ kind: "erase", x0: drag.x0, y0: drag.y0, x1: drag.x1, y1: drag.y1 });
        drawBuilder();
      } else if (drag && drag.moved) drawBuilder();
      drag = null;
    });
    const logoRows = jb.logos.map((l, k) => h("div", { class: "cr-rule-line" }, h("span", {}, l.name),
      h("label", {}, "Size"), h("input", { type: "range", min: 2, max: 100, value: Math.round(l.w * 100),
        onchange: (ev) => { l.w = Number(ev.target.value) / 100; drawBuilder(); } }),
      btn("REMOVE", "ghost danger", () => { jb.logos.splice(k, 1); drawBuilder(); })));
    put(box, 
      h("div", { class: "cr-jb" },
        h("div", { class: "cr-jb-view" }, cv),
        h("div", { class: "cr-jb-tools" },
          h("p", { class: "cr-h" }, "COLOURS"), h("p", { class: "field-hint" }, "Click a colour to change it everywhere on this part."),
          h("div", { class: "cr-swatches" }, swatches),
          h("div", { class: "cr-rule-line" }, h("label", {}, "How close a colour counts"), tol),
          h("p", { class: "cr-h" }, "PINSTRIPES"),
          h("div", { class: "cr-rule-line" }, stripeColour, h("label", {}, "Width"), stripeWidth, h("label", {}, "Every"), stripeGap,
            btn("ADD PINSTRIPES", "ghost", () => {
              jb.ops.push({ kind: "stripes", colour: unhex(stripeColour.value), width: Number(stripeWidth.value),
                gap: Number(stripeGap.value), offset: 0 });
              drawBuilder();
            })),
          h("p", { class: "cr-h" }, "LOGOS"),
          btn("ADD A LOGO", "ghost", async () => {
            const file = await pickFile("image/png,image/webp,image/jpeg");
            if (!file) return;
            try {
              const img = await loadImage(URL.createObjectURL(file));
              jb.logos.push({ img, name: file.name, x: 0.5, y: 0.5, w: 0.2 });
              drawBuilder();
            } catch (err) { toast(err.message, true); }
          }, "Adds a picture; drag it on the part to place it."),
          logoRows,
          h("p", { class: "cr-h" }, "OLD LETTERING"),
          h("div", { class: "cr-rule-line" },
            btn(jb.tool === "erase" ? "DRAG A BOX ON THE PART" : "TAKE LETTERING OFF", jb.tool === "erase" ? "mint" : "ghost",
              () => { jb.tool = jb.tool === "erase" ? "swap" : "erase"; drawBuilder(); },
              "Then drag a box over the old lettering: it is filled with the fabric colour.")),
          h("p", { class: "cr-h" }, "SAVE"),
          h("div", { class: "cr-rule-line" }, scaleSel,
            btn("UNDO", "ghost", () => { if (jb.ops.length) { jb.ops.pop(); drawBuilder(); } }),
            btn("START OVER", "ghost", () => { jb.ops = []; jb.logos = []; drawBuilder(); })),
          btn("SAVE TO MY MOD", "mint", saveBuilder, "Saves this part as a picture in your mod."),
          savingLine(jb.part.saving, () => { jb.slotKey = null; renderBuilder(); }))));
  }

  let soonTimer = null;
  function drawBuilderSoon() {
    if (soonTimer) return;
    soonTimer = setTimeout(() => { soonTimer = null; drawBuilder(); }, 120);
  }

  // PNG writing in the page (CompressionStream), so the mask in the alpha is never premultiplied by a canvas
  const CRC = new Uint32Array(256).map((_, n) => { let c = n; for (let k = 0; k < 8; k++) c = c & 1 ? 0xedb88320 ^ (c >>> 1) : c >>> 1; return c; });
  function crc32(bytes) { let c = 0xffffffff; for (let i = 0; i < bytes.length; i++) c = CRC[(c ^ bytes[i]) & 0xff] ^ (c >>> 8); return (c ^ 0xffffffff) >>> 0; }
  function chunk(type, data) {
    const out = new Uint8Array(12 + data.length);
    const dv = new DataView(out.buffer);
    dv.setUint32(0, data.length);
    out.set(new TextEncoder().encode(type), 4);
    out.set(data, 8);
    dv.setUint32(8 + data.length, crc32(out.subarray(4, 8 + data.length)));
    return out;
  }
  async function encodePng(w, hgt, rgba) {
    const stride = w * 4 + 1;
    const raw = new Uint8Array(stride * hgt);
    for (let y = 0; y < hgt; y++) raw.set(rgba.subarray(y * w * 4, (y + 1) * w * 4), y * stride + 1);
    const z = new Uint8Array(await new Response(new Blob([raw]).stream().pipeThrough(new CompressionStream("deflate"))).arrayBuffer());
    const head = new Uint8Array(13);
    const dv = new DataView(head.buffer);
    dv.setUint32(0, w); dv.setUint32(4, hgt); head[8] = 8; head[9] = 6;
    return new Blob([new Uint8Array([137, 80, 78, 71, 13, 10, 26, 10]), chunk("IHDR", head), chunk("IDAT", z), chunk("IEND", new Uint8Array(0))],
      { type: "image/png" });
  }

  async function saveBuilder() {
    if (jb.busy || !jb.base) return;
    jb.busy = true;
    toast("Saving …");
    try {
      const out = render(jb.scale);
      const rgba = new Uint8Array(out.colour.buffer.slice(0));
      for (let i = 0; i < out.alpha.length; i++) rgba[i * 4 + 3] = out.alpha[i];
      const blob = await encodePng(out.w, out.h, rgba);
      const up = await upload(blob, false);
      const r = await post("tex/replace", { path: jb.part.path, name: jb.part.entry.name, upload: up });
      if (!r.ok) throw new Error(r.data.error);
      wrote(r.data, jb.part.label);
    } catch (err) { toast(err.message, true); } finally { jb.busy = false; }
  }

  // ---- routing ---------------------------------------------------------------------------------------------------
  let started = { files: false, textures: false };
  function onRoute() {
    const want = location.hash.replace("#", "");
    if (want === "files" && !started.files) { started.files = true; gfLoad(); gfRenderSide(); }
    if (want === "textures" && !started.textures) { started.textures = true; renderTabs(); loadCatalog(); renderSide(); }
  }
  window.addEventListener("hashchange", onRoute);
  window.openTexturesPack = openPackFromFiles;   // ROSTERS > SWAP A UNIVERSITY opens a college's uniform packs here
  window.createShared = { upload, pickFile, savingLine, exportsDone, wrote };   // the SOUNDS screen (sounds.js) uses these
  if (["files", "textures"].includes(location.hash.replace("#", ""))) route();
  onRoute();
})();
