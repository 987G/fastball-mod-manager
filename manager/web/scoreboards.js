"use strict";
/* SCOREBOARDS screen: a sandbox that draws a theme's overlays (the scorebug, the ticker...) with their real textures
 * for a pretend game, plays their animations, and edits pieces, colours and text. Edits are saved as Mod the Show
 * Manager's layout recipes (layouts/*.json) or as a style mod "Scorebug: <name>". Loaded after app.js and create.js
 * (defer); adds its own pill and screen; uses app.js's helpers (h, $, api, toast, dialog, confirmDialog, SCREENS,
 * route) and create.js's window.createShared. Requests go to /api/create/scoreboards/ (app/scoreboardsapi.py). */
(() => {
  const C = "/api/create/";
  const get = (path, query) => api(C + "scoreboards/" + path + (query ? "?" + new URLSearchParams(query) : ""));
  const post = (path, body) => api(C + "scoreboards/" + path, body);
  const shared = () => window.createShared;
  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
  const put = (el, ...kids) => el.replaceChildren(...kids.flat(Infinity).filter((k) => k !== null && k !== undefined && k !== false));
  const btn = (label, cls, onclick, title) => h("button", { class: "btn small " + (cls || "ghost"), type: "button",
    onclick, title: title || null }, label);
  const hex = (c) => "#" + c.slice(0, 3).map((v) => v.toString(16).padStart(2, "0")).join("");
  const num = (v, d) => (v === "" || v === null || v === undefined || Number.isNaN(+v) ? d : +v);
  const W = 1920, H = 1080;
  const PROPS = { 0: "x", 1: "y", 7: "w", 8: "h", 11: "a" };
  const FONTS = 39;

  // ---- pill and screen ---------------------------------------------------------------------------------------------
  const builds = document.querySelector('#nav [data-screen="builds"]');
  builds.before(h("a", { class: "pill", href: "#scoreboards", "data-screen": "scoreboards" }, "SCOREBOARDS"));
  SCREENS.push("scoreboards");
  const screen = h("section", { class: "screen create sb", id: "screen-scoreboards", hidden: true });
  $("main").append(screen);

  const st = {
    themes: [], theme: "THEME1", info: null, asset: null, teams: [], forced: {}, scene: null, sel: null,
    edits: blank(), everyPiece: false, anim: { list: [], index: null, tracks: null, frame: 0, playing: false },
    base: { index: undefined, tracks: null }, pop: { index: null, tracks: null },
    zoom: false, layers: false, seq: 0, images: new Map(), tinted: new Map(), rects: [], drag: null,
    game: { away: { abbr: "SD" }, home: { abbr: "HOU" }, away_score: 3, home_score: 2, inning: 6, bottom: false,
      balls: 1, strikes: 2, outs: 1, bases: [1, 0, 0] },
    // phase 7b: screens (themes, broadcast packs, parks' boards), designs and the graph view
    screens: null, mode: "layout", design: null, dsel: null, starters: null, graph: false, entrance: null,
    boardColours: null, matchKeep: true, matchFont: false,
    // phase 7c: imported fonts (the Saving-to mod's, from fonts?theme=) and the FontFaces the preview draws with
    fonts: null, faces: new Map(),
  };
  function blank() { return { move: {}, pieces: [], colours: [], text: {}, nodes: [] }; }

  const top = h("div", { class: "cr-top sb-top" });
  const canvas = h("canvas", { class: "sb-canvas", width: W, height: H, tabindex: "0",
    "aria-label": "The overlay as the game draws it; click a piece to change it" });
  const gameRow = h("div", { class: "sb-row sb-game" });
  const animRow = h("div", { class: "sb-row sb-anim" });
  const sceneRow = h("div", { class: "sb-row sb-scene" });
  const note = h("p", { class: "field-hint sb-note" });
  const side = h("aside", { class: "cr-side sb-side" });
  const graphBox = h("div", { class: "sb-graph", hidden: true });
  screen.append(top, h("div", { class: "cr-layout sb-layout" },
    h("section", { class: "panel cr-panel sb-stage" },
      h("div", { class: "panel-head" }, h("h2", { class: "panel-h" }, "SCOREBOARDS"),
        h("span", { class: "panel-count", id: "sb-count" })),
      h("p", { class: "lib-hint" }, "The game's scorebug and overlays for a pretend moment of a game. Click a piece to change it; drag the red box to move the whole overlay."),
      h("div", { class: "sb-canvas-wrap" }, canvas, graphBox), note, gameRow, sceneRow, animRow),
    side));

  // ---- top bar: theme, overlay, saving -------------------------------------------------------------------------
  function renderTop() {
    const opt = (t) => h("option", { value: t.id, selected: t.id === st.theme, disabled: t.ok === false }, t.label);
    const sc = st.screens;
    const themeSel = h("select", { "aria-label": "Screen", onchange: (ev) => setTheme(ev.target.value) },
      sc ? [h("optgroup", { label: "Scorebug themes" }, st.themes.map(opt)),
        h("optgroup", { label: "Broadcast screens" }, sc.broadcast.map(opt)),
        h("optgroup", { label: "Stadium boards" }, sc.parks.flatMap((p) => p.files.map((f) =>
          opt({ id: f.id, label: `${p.park} · ${f.name}` }))))]
        : st.themes.map(opt));
    if (st.mode === "design") return renderDesignTop(themeSel);
    const overlays = st.info ? st.info.overlays : [];
    const overlaySel = h("select", { "aria-label": "Overlay", onchange: (ev) => setAsset(ev.target.value) },
      overlays.map((o) => h("option", { value: o.name, selected: o.name === st.asset }, o.name)));
    put(top, h("div", { class: "sb-bar" },
      h("label", { class: "sb-field" }, "SCREEN ", themeSel),
      h("label", { class: "sb-field" }, "OVERLAY ", overlaySel),
      stylesMenu(),
      btn("SAVE TO MY MOD", "mint", save, "Saves your changes as a layout recipe in the mod named below."),
      btn("SAVE AS STYLE…", "ghost", saveStyle, "Makes a small mod of its own holding this look."),
      btn("BACK TO THE GAME'S LOOK", "ghost", resetAll, "Takes every change on this overlay away.")),
    st.info ? shared().savingLine(st.info.saving, () => loadTheme()) : null);
  }

  async function start() {
    const [t, teams, starters] = await Promise.all([get("screens"), get("teams"), get("design/starters")]);
    if (!t.ok) { note.textContent = t.data.error; return; }
    st.themes = t.data.themes;
    st.screens = t.data;
    st.starters = starters.ok ? starters.data : null;
    st.teams = teams.ok ? teams.data.teams : [];
    const first = st.themes.find((x) => x.ok);
    if (!first) { note.textContent = "The game's scorebug themes are not in its file list."; renderTop(); return; }
    st.theme = first.id;
    await loadTheme();
  }

  async function loadTheme() {
    const r = await get("theme", { theme: st.theme });
    if (!r.ok) { note.textContent = r.data.error; return; }
    st.info = r.data;
    if (!st.info.overlays.some((o) => o.name === st.asset)) st.asset = st.info.overlays.length ? st.info.overlays[0].name : null;
    renderTop();
    loadFonts();
    await loadSaved();
  }

  async function loadSaved() {
    st.edits = blank();
    st.forced = {};
    st.sel = null;
    st.anim = { list: [], index: null, tracks: null, frame: 0, playing: false };
    st.base = { index: undefined, tracks: null };
    st.pop = { index: null, tracks: null };
    if (st.asset) {
      const r = await get("saved", { theme: st.theme, asset: st.asset });
      if (r.ok && r.data.state) st.edits = Object.assign(blank(), r.data.state);
    }
    renderGame();
    redraw();
  }

  function setTheme(id) {
    st.theme = id;
    st.boardColours = null;
    if (st.mode !== "design") { loadTheme(); return; }
    const fits = st.design.replaces ? /^PRESOSDS/.test(id) : st.themes.some((t) => t.id === id);
    if (!fits) { leaveDesign(); return; }   // a scorebug design goes on a theme, a card on a broadcast pack
    renderTop();
    redraw();
  }
  function setAsset(name) { st.asset = name; renderTop(); loadSaved(); }

  // ---- the pretend game --------------------------------------------------------------------------------------------
  function team(abbr) { return st.teams.find((t) => t.abbr === abbr) || { abbr, id: 0, colour: "#808080", colour2: "#ffffff" }; }
  function gameBody() {
    const g = st.game;
    const side = (s) => { const t = team(s.abbr); return { abbr: t.abbr, id: t.id, colour: s.colour || t.colour, colour2: t.colour2, cc: !!s.cc }; };
    return Object.assign({}, g, { away: side(g.away), home: side(g.home) });
  }

  function renderGame() {
    const g = st.game;
    const teamSel = (s, label) => h("label", { class: "sb-field" }, label + " ",
      h("select", { "aria-label": label, onchange: (ev) => { s.abbr = ev.target.value; s.colour = null; redraw(); renderGame(); } },
        st.teams.map((t) => h("option", { value: t.abbr, selected: t.abbr === s.abbr }, t.abbr))),
      h("input", { type: "color", value: s.colour || team(s.abbr).colour, title: "The team's colour in this preview",
        onchange: (ev) => { s.colour = ev.target.value; redraw(); } }),
      h("label", { class: "sb-check", title: "Show this team in its City Connect look" },
        h("input", { type: "checkbox", checked: !!s.cc, onchange: (ev) => { s.cc = ev.target.checked; redraw(); } }), "CC"));
    const n = (key, label, max) => h("label", { class: "sb-field" }, label + " ",
      h("input", { type: "number", min: "0", max: String(max), value: String(g[key]), class: "sb-num",
        onchange: (ev) => { g[key] = Math.max(0, Math.min(max, num(ev.target.value, 0))); redraw(); } }));
    const half = h("select", { "aria-label": "Half inning", onchange: (ev) => { g.bottom = ev.target.value === "bot"; redraw(); } },
      h("option", { value: "top", selected: !g.bottom }, "TOP"), h("option", { value: "bot", selected: g.bottom }, "BOTTOM"));
    const base = (i, label) => h("label", { class: "sb-check" }, h("input", { type: "checkbox", checked: !!g.bases[i],
      onchange: (ev) => { g.bases[i] = ev.target.checked ? 1 : 0; redraw(); } }), label);
    put(gameRow, h("span", { class: "sb-row-h" }, "GAME"), teamSel(g.away, "AWAY"), n("away_score", "", 99),
      teamSel(g.home, "HOME"), n("home_score", "", 99), n("inning", "INNING", 30), half,
      n("balls", "BALLS", 3), n("strikes", "STRIKES", 2), n("outs", "OUTS", 3),
      base(0, "1ST"), base(1, "2ND"), base(2, "3RD"));
  }

  // ---- drawing -----------------------------------------------------------------------------------------------------
  let drawTimer = null;
  function redraw() { clearTimeout(drawTimer); drawTimer = setTimeout(fetchScene, 120); }

  async function fetchScene() {
    if (!st.asset && st.mode !== "design") return;
    const seq = ++st.seq;
    const r = st.mode === "design"
      ? await post("design/draw", { theme: st.theme, design: st.design, game: gameBody(), forced: st.forced })
      : await post("draw", { theme: st.theme, asset: st.asset, game: gameBody(), forced: st.forced, state: st.edits });
    if (seq !== st.seq) return;
    if (!r.ok) {
      note.textContent = r.data.error;
      toast(r.data.error, true);
      if (st.mode === "design") renderSide();
      return;
    }
    st.scene = r.data;
    st.anim.list = r.data.animations;
    if (st.base.index === undefined) st.base.index = r.data.scene;
    for (const layer of [st.base, st.pop, st.anim]) {
      layer.tracks = layer.index === null || layer.index === undefined ? null : await loadTracks(layer.index, true);
      if (seq !== st.seq) return;
    }
    note.textContent = r.data.guessed ? `The sandbox guessed ${r.data.guessed} things it can't know from a pretend game (shown as the game's first look).` : "";
    $("sb-count").textContent = st.mode === "design" ? `${Object.keys(r.data.design_pieces).length} design pieces`
      : `${r.data.nodes.length} pieces`;
    if (st.mode === "design" && st.graph) renderGraph();
    renderScene();
    renderAnim();
    renderSide();
    paint();
    loadPictures();
  }

  async function loadPictures() {
    const sc = st.scene;
    if (!sc) return;
    const want = new Map();   // pack -> Set(indices)
    for (const t of Object.values(sc.textures)) if (t.index !== null && t.drawable !== false && !st.images.has(picKey(sc.pack, t))) {
      if (!want.has(sc.pack)) want.set(sc.pack, new Set());
      want.get(sc.pack).add(t.index);
    }
    for (const l of sc.logos) if (l.index !== null && !st.images.has(l.pack + "#" + l.index)) {
      if (!want.has(l.pack)) want.set(l.pack, new Set());
      want.get(l.pack).add(l.index);
    }
    for (const [pack, set] of want) {
      const r = await post("pictures", { pack, indices: [...set] });
      if (!r.ok) { note.textContent = r.data.error; continue; }
      let job = r.data;
      for (let i = 0; i < 600 && job.running; i++) {
        await sleep(500);
        const j = await api(C + "tex/job?" + new URLSearchParams({ id: job.job }));
        if (!j.ok) break;
        job = j.data;
        job.ready.forEach((idx) => loadImage(pack, idx));
      }
      if (job.error) note.textContent = job.error;
      job.ready.forEach((idx) => loadImage(pack, idx));
    }
    for (const t of Object.values(sc.textures)) if (t.mine) loadMine(sc.pack, t);
    for (const file of Object.values(sc.own_pictures || {})) loadOwn(file);
  }
  function loadOwn(file) {
    const k = "own#" + st.design.name + "#" + file;
    if (st.images.has(k)) return;
    const img = new Image();
    st.images.set(k, img);
    img.onload = () => { st.tinted.clear(); paint(); };
    img.onerror = () => retryLater(k, () => loadOwn(file));
    img.src = C + "scoreboards/design/picture?" + new URLSearchParams({ design: st.design.name, file, v: Date.now() });
  }

  const retried = new Set();
  function retryLater(k, again) {
    st.images.delete(k);
    if (retried.has(k)) return;   // once: a picture that still fails is left out
    retried.add(k);
    setTimeout(again, 3000);
  }
  function picKey(pack, t) { return pack + "#" + t.index + (t.mine ? "#mine" : ""); }
  function loadImage(pack, idx) {
    const k = pack + "#" + idx;
    if (st.images.has(k)) return;
    const img = new Image();
    st.images.set(k, img);
    img.onload = () => { st.tinted.clear(); paint(); };
    img.onerror = () => retryLater(k, () => loadImage(pack, idx));
    img.src = C + "tex/picture?" + new URLSearchParams({ path: pack, i: idx, kind: "full" });
  }
  function loadMine(pack, t) {
    const k = picKey(pack, t);
    if (st.images.has(k)) return;
    const img = new Image();
    st.images.set(k, img);
    img.onload = () => { st.tinted.clear(); paint(); };
    img.onerror = () => retryLater(k, () => loadMine(pack, t));
    img.src = C + "tex/mine?" + new URLSearchParams({ path: pack, name: t.name, v: Date.now() });
  }

  function imageOf(n) {
    const sc = st.scene;
    const own = sc.own_pictures && sc.own_pictures[n.key];
    if (own) return st.images.get("own#" + st.design.name + "#" + own);
    if (n.logo) {
      const l = sc.logos.find((x) => x.name === n.logo.name && x.pack === n.logo.pack);
      return l && l.index !== null ? st.images.get(l.pack + "#" + l.index) : null;
    }
    const t = n.texture && sc.textures[n.texture];
    if (!t || t.index === null) return null;
    return st.images.get(picKey(sc.pack, t)) || st.images.get(sc.pack + "#" + t.index);
  }

  function tintedImage(img, rgb) {
    if (rgb[0] === 255 && rgb[1] === 255 && rgb[2] === 255) return img;
    const k = img.src + "|" + rgb.join(",");
    let c = st.tinted.get(k);
    if (c) return c;
    c = h("canvas", { width: img.naturalWidth || 1, height: img.naturalHeight || 1 });
    const x = c.getContext("2d");
    x.drawImage(img, 0, 0);
    x.globalCompositeOperation = "multiply";
    x.fillStyle = `rgb(${rgb[0]},${rgb[1]},${rgb[2]})`;
    x.fillRect(0, 0, c.width, c.height);
    x.globalCompositeOperation = "destination-in";
    x.drawImage(img, 0, 0);
    if (st.tinted.size > 400) st.tinted.clear();
    st.tinted.set(k, c);
    return c;
  }

  /** a node's box and alpha: the scene's animation at its end, the pop-up's at its end, then the animation
   * played or stepped at the frame now shown */
  function animated(n) {
    const out = { x: n.x, y: n.y, w: n.w, h: n.h, a: null };
    if (st.entrance !== null && st.mode === "design") entranceAt(n, out);
    for (const [layer, frame] of [[st.base, Infinity], [st.pop, Infinity], [st.anim, st.anim.frame]]) {
      const tr = layer.tracks;
      if (!tr) continue;
      for (const t of tr.byKey.get(n.key) || []) {
        const p = PROPS[t.prop];
        if (p) out[p] = valueAt(t.keys, frame);
      }
    }
    return out;
  }
  function animatedKeys() {
    const keys = new Set();
    for (const layer of [st.base, st.pop, st.anim]) if (layer.tracks) for (const k of layer.tracks.byKey.keys()) keys.add(k);
    return keys;
  }
  function valueAt(keys, f) {
    if (!keys.length) return 0;
    if (f <= keys[0][0]) return keys[0][1];
    for (let i = 1; i < keys.length; i++) {
      if (f <= keys[i][0]) {
        const [f0, v0] = keys[i - 1], [f1, v1] = keys[i];
        return f1 === f0 ? v1 : v0 + (v1 - v0) * (f - f0) / (f1 - f0);
      }
    }
    return keys[keys.length - 1][1];
  }

  function paint() {
    const sc = st.scene;
    const ctx = canvas.getContext("2d");
    ctx.setTransform(1, 0, 0, 1, 0, 0);
    ctx.clearRect(0, 0, W, H);
    ctx.fillStyle = "#1f3b2a";
    ctx.fillRect(0, 0, W, H);
    if (!sc) return;
    const kids = new Map();
    for (const n of sc.nodes) {
      if (!kids.has(n.parent)) kids.set(n.parent, []);
      kids.get(n.parent).push(n);
    }
    st.rects = [];
    let view = [1, 0, 0];
    if (st.zoom && sc.frame) {
      const f = sc.frame, m = 40;
      const s = Math.min(W / (f.w + 2 * m), H / (f.h + 2 * m));
      view = [s, -(f.x - m) * s + (W - (f.w + 2 * m) * s) / 2, -(f.y - m) * s + (H - (f.h + 2 * m) * s) / 2];
    }
    st.view = view;
    ctx.setTransform(view[0], 0, 0, view[0], view[1], view[2]);
    const animKeys = animatedKeys();
    const walk = (n, ox, oy, sx, sy, alpha, rgb, tint) => {
      const b = animated(n);
      const a = (b.a !== null ? b.a : n.colour[3]) / 255 * alpha;
      if (a <= 0.003) return;
      if (n.hidden && !st.layers && !animKeys.has(n.key)) return;
      if (n.additive && !st.layers) return;   // glows the game flashes in: ANIMATION LAYERS shows them
      const x = ox + b.x * sx, y = oy + b.y * sy;
      const nsx = sx * (n.scale[0] || 1), nsy = sy * (n.scale[1] || 1);
      const w = b.w * nsx, hh = b.h * nsy;
      const col = [rgb[0] * n.colour[0] / 255, rgb[1] * n.colour[1] / 255, rgb[2] * n.colour[2] / 255];
      const t = n.tint || tint;
      ctx.save();
      if (n.additive) ctx.globalCompositeOperation = "lighter";
      if (n.clip) { ctx.beginPath(); ctx.rect(x, y, w, hh); ctx.clip(); }
      if (n.kind === "image") {
        const art = t && !n.logo ? col.map((v, i) => v * t[i] / 255) : col;
        const img = imageOf(n);
        ctx.globalAlpha = a;
        if (img && img.complete && img.naturalWidth) {
          ctx.drawImage(tintedImage(img, art.map(Math.round)), x, y, w, hh);
        } else if (!n.texture && !n.logo) {
          ctx.fillStyle = `rgb(${art.map(Math.round).join(",")})`;
          ctx.fillRect(x, y, w, hh);
        }
        st.rects.push({ n, x, y, w, h: hh });
      } else if (n.kind === "text" && n.text) {
        drawText(ctx, n, x, y, w, hh, a, col, nsy);
        st.rects.push({ n, x, y, w, h: hh });
      }
      for (const k of kids.get(n.id) || []) walk(k, x, y, nsx, nsy, a, col, t);
      ctx.restore();
    };
    for (const n of kids.get(-1) || []) walk(n, 0, 0, 1, 1, 1, [255, 255, 255], null);
    // the selected piece and the overlay's frame
    ctx.lineWidth = 2 / view[0];
    if (sc.frame) {
      const f = sc.frame;
      ctx.strokeStyle = "#ff3b3b";
      ctx.setLineDash([10 / view[0], 6 / view[0]]);
      ctx.strokeRect(f.x, f.y, f.w, f.h);
      ctx.setLineDash([]);
    }
    const selKey = st.mode === "design" ? designKey(st.dsel) : st.sel;
    const sel = selKey ? st.rects.find((r) => r.n.key === selKey) : null;
    if (sel) { ctx.strokeStyle = "#4fe3ae"; ctx.strokeRect(sel.x - 2, sel.y - 2, sel.w + 4, sel.h + 4); }
  }

  function drawText(ctx, n, x, y, w, hh, a, col, scale) {
    const size = Math.max(4, (n.size || 20) * scale);
    const face = faceFor(n.font);
    ctx.font = face ? `${size}px "${face}"` : `700 ${size}px "Oswald", "Arial Narrow", "Segoe UI", sans-serif`;
    ctx.textBaseline = "middle";
    ctx.textAlign = n.align === 1 ? "center" : n.align === 2 ? "right" : "left";
    const tx = n.align === 1 ? x + w / 2 : n.align === 2 ? x + w : x;
    const lines = String(n.text).split("\n");
    const lh = size * 1.05;
    let ty = y + hh / 2 - (lines.length - 1) * lh / 2;
    ctx.globalAlpha = a;
    for (const line of lines) {
      if (n.outline && n.outline[3] > 0) {
        ctx.lineWidth = Math.max(1, size / 12);
        ctx.strokeStyle = `rgba(${n.outline[0]},${n.outline[1]},${n.outline[2]},${n.outline[3] / 255})`;
        ctx.strokeText(line, tx, ty);
      }
      ctx.fillStyle = `rgb(${col.map(Math.round).join(",")})`;
      ctx.fillText(line, tx, ty);
      ty += lh;
    }
  }

  // ---- clicking and dragging on the screen -------------------------------------------------------------------
  function at(ev) {
    const r = canvas.getBoundingClientRect();
    const px = (ev.clientX - r.left) * W / r.width, py = (ev.clientY - r.top) * H / r.height;
    const v = st.view || [1, 0, 0];
    return [(px - v[1]) / v[0], (py - v[2]) / v[0]];
  }
  canvas.addEventListener("mousedown", (ev) => {
    if (!st.scene) return;
    const [x, y] = at(ev);
    // the smallest piece under the pointer (the last drawn of equal ones): plates under text don't steal clicks
    let hit = null;
    for (const r of st.rects) {
      if (x >= r.x && x <= r.x + r.w && y >= r.y && y <= r.y + r.h && (!hit || r.w * r.h <= hit.w * hit.h)) hit = r;
    }
    const f = st.scene.frame;
    if (st.mode === "design") {
      const path = hit ? st.scene.design_pieces[hit.n.key] : null;
      if (path && !ev.shiftKey) {
        const p = pieceAt(path);
        st.dsel = path;
        st.drag = { x, y, piece: p, at: [...(p.box || p.at || [0, 0, 0, 0])] };
        renderSide();
        paint();
        return;
      }
    }
    if (!hit && f && x >= f.x && x <= f.x + f.w && y >= f.y && y <= f.y + f.h || (ev.shiftKey && f)) {
      st.drag = { x, y, fx: f.x, fy: f.y };
      return;
    }
    st.sel = hit ? hit.n.key : null;
    renderSide();
    paint();
  });
  canvas.addEventListener("mousemove", (ev) => {
    if (!st.drag) return;
    const [x, y] = at(ev);
    if (st.drag.piece) {
      const p = st.drag.piece, a = st.drag.at, key = p.box ? "box" : "at";
      if (!p.box && !p.at) return;   // a piece filling its parent has no place of its own to drag
      p[key] = [Math.round(a[0] + x - st.drag.x), Math.round(a[1] + y - st.drag.y), a[2], a[3]];
      st.drag.moved = true;
      return;
    }
    const f = st.scene.frame;
    f.x = Math.round(st.drag.fx + x - st.drag.x);
    f.y = Math.round(st.drag.fy + y - st.drag.y);
    paint();
  });
  window.addEventListener("mouseup", () => {
    if (!st.drag) return;
    const d = st.drag;
    st.drag = null;
    if (d.piece) { if (d.moved) { renderSide(); redraw(); } return; }
    const f = st.scene.frame;
    if (st.mode === "design") { st.design.x = f.x; st.design.y = f.y; renderSide(); redraw(); return; }
    setMove({ x: f.x, y: f.y });
  });

  // ---- scene, pop-ups and switches ----------------------------------------------------------------------------
  function renderScene() {
    const sc = st.scene;
    const named = (a) => (a.name ? a.name.replace(/^ACT_/, "").replace(/_/g, " ") : `Animation ${a.index + 1}`);
    const layerSel = (layer, label, list, none) => h("select", { "aria-label": label, onchange: async (ev) => {
      layer.index = ev.target.value === "" ? null : +ev.target.value;
      layer.tracks = layer.index === null ? null : await loadTracks(layer.index);
      paint();
    } }, h("option", { value: "" }, none), list.map((a) => h("option", { value: a.index, selected: a.index === layer.index }, named(a))));
    const sceneSel = layerSel(st.base, "Scene", st.anim.list, "As stored");
    const popSel = layerSel(st.pop, "Pop-up", st.anim.list.filter((a) => a.name && /_(IN|ON)$/.test(a.name)), "None");
    const switches = sc ? sc.switches.filter((s) => s.query) : [];
    const swSel = h("select", { "aria-label": "Switch", class: "sb-switch" },
      switches.map((s, i) => h("option", { value: i }, `${s.query} (look ${s.picked + 1} of ${s.looks})${st.forced[s.key] !== undefined ? " *" : ""}`)));
    const lookSel = h("select", { "aria-label": "Look" });
    const fillLooks = () => {
      const s = switches[+swSel.value];
      put(lookSel, s ? Array.from({ length: s.looks }, (_, i) => h("option", { value: i, selected: i === s.picked }, `Look ${i + 1}`)) : []);
    };
    swSel.addEventListener("change", fillLooks);
    lookSel.addEventListener("change", () => {
      const s = switches[+swSel.value];
      if (s) { st.forced[s.key] = +lookSel.value; redraw(); }
    });
    fillLooks();
    put(sceneRow, h("span", { class: "sb-row-h" }, "SCENE"),
      h("label", { class: "sb-field", title: "Which state of the overlay is drawn: the game brings pieces in with these animations" }, "IN PLAY ", sceneSel),
      h("label", { class: "sb-field", title: "A panel that comes and goes, shown as it ends up" }, "POP-UP ", popSel),
      switches.length ? h("label", { class: "sb-field sb-grow" }, "SWITCH ", swSel, lookSel) : null,
      btn("FOLLOW THE GAME", "ghost", () => { st.forced = {}; redraw(); }, "Every switch shows what the pretend game asks for again."),
      h("label", { class: "sb-check", title: "Draws the glows and flashes the game only shows while an animation plays" },
        h("input", { type: "checkbox", checked: st.layers, onchange: (ev) => { st.layers = ev.target.checked; paint(); } }), "ANIMATION LAYERS"),
      h("label", { class: "sb-check", title: "Fills the view with the overlay" },
        h("input", { type: "checkbox", checked: st.zoom, onchange: (ev) => { st.zoom = ev.target.checked; paint(); } }), "ZOOM IN"),
      st.mode === "design" ? h("label", { class: "sb-check", title: "Shows the design as data, rules and pieces joined by wires" },
        h("input", { type: "checkbox", checked: st.graph, onchange: (ev) => { st.graph = ev.target.checked; renderGraph(); } }), "GRAPH VIEW") : null);
  }

  // ---- animations ------------------------------------------------------------------------------------------------
  async function loadTracks(index, quiet) {
    const r = await post("tracks", { theme: st.theme, asset: st.asset, state: st.edits, index });
    if (!r.ok) { if (!quiet) toast(r.data.error, true); return null; }
    const byKey = new Map();
    for (const t of r.data.tracks) {
      if (!byKey.has(t.key)) byKey.set(t.key, []);
      byKey.get(t.key).push(t);
    }
    return { frames: r.data.frames, byKey };
  }

  function renderAnim() {
    if (st.mode === "design") return renderEntrance();
    const a = st.anim;
    const sel = h("select", { "aria-label": "Animation", onchange: async (ev) => {
      stopPlay();
      if (ev.target.value === "") { a.index = null; a.tracks = null; renderAnim(); paint(); return; }
      a.frame = 0;
      a.index = +ev.target.value;
      a.tracks = await loadTracks(a.index);
      renderAnim();
      paint();
    } }, h("option", { value: "" }, "None"), a.list.map((x) => h("option", { value: x.index, selected: x.index === a.index },
      (x.name ? x.name.replace(/^ACT_/, "").replace(/_/g, " ") : `Animation ${x.index + 1}`) + ` (${x.frames} frames)`)));
    const frames = a.tracks ? a.tracks.frames : 0;
    const slider = h("input", { type: "range", min: "0", max: String(frames), value: String(a.frame), disabled: !a.tracks,
      class: "sb-slider", "aria-label": "Frame", oninput: (ev) => { a.frame = +ev.target.value; label.textContent = frameText(); paint(); } });
    const label = h("span", { class: "sb-frame" }, frameText());
    const step = (d) => () => { a.frame = Math.max(0, Math.min(frames, a.frame + d)); slider.value = a.frame; label.textContent = frameText(); paint(); };
    put(animRow, h("span", { class: "sb-row-h" }, "ANIMATION"), sel,
      btn("◀", "ghost", step(-1), "One frame back"), slider, btn("▶", "ghost", step(1), "One frame on"),
      btn(a.playing ? "STOP" : "PLAY", "ghost", () => (a.playing ? stopPlay() : play()), "Plays the animation at the game's 60 frames a second."),
      label);
    function frameText() { return a.tracks ? `${a.frame} / ${frames}` : ""; }
  }

  let raf = null;
  function play() {
    const a = st.anim;
    if (!a.tracks) return;
    a.playing = true;
    if (a.frame >= a.tracks.frames) a.frame = 0;
    let last = performance.now();
    const tick = (now) => {
      a.frame = Math.min(a.tracks.frames, a.frame + (now - last) * 60 / 1000);
      last = now;
      paint();
      if (a.frame >= a.tracks.frames) { stopPlay(); return; }
      raf = requestAnimationFrame(tick);
    };
    raf = requestAnimationFrame(tick);
    renderAnim();
  }
  function stopPlay() {
    cancelAnimationFrame(raf);
    st.anim.playing = false;
    st.anim.frame = Math.round(st.anim.frame);
    renderAnim();
  }

  // ---- the right-hand column: overlay place, chosen piece, colours, text, textures ----------------------------
  function setMove(m) {
    st.edits.move = Object.assign({}, st.edits.move, m);
    for (const k of Object.keys(st.edits.move)) if (st.edits.move[k] === null) delete st.edits.move[k];
    redraw();
  }

  function nodeEdit(key) {
    const [asset, off] = key.split(":");
    let e = st.edits.nodes.find((x) => x.asset === asset && x.node === +off);
    if (!e) { e = { asset, node: +off }; st.edits.nodes.push(e); }
    return e;
  }
  function pieceRule(texture) {
    let r = st.edits.pieces.find((x) => x.texture === texture);
    if (!r) { r = { texture }; st.edits.pieces.push(r); }
    return r;
  }
  function tidy() {
    st.edits.nodes = st.edits.nodes.filter((e) => Object.keys(e).length > 2);
    st.edits.pieces = st.edits.pieces.filter((r) => Object.keys(r).length > 1);
  }

  function field(label, input, hint) {
    return h("label", { class: "sb-prop", title: hint || null }, h("span", {}, label), input);
  }

  function renderSide() {
    const sc = st.scene;
    if (st.mode === "design") { put(side, designSide()); return; }
    if (!sc) { put(side, boardsBox()); return; }
    const f = sc.frame || { x: 0, y: 0, w: 0, h: 0 };
    const mv = st.edits.move;
    const presets = [["TOP LEFT", 40, 40], ["TOP RIGHT", W - f.w - 40, 40], ["BOTTOM LEFT", 40, H - f.h - 40],
      ["BOTTOM RIGHT", W - f.w - 40, H - f.h - 40], ["BOTTOM CENTRE", Math.round((W - f.w) / 2), H - f.h - 40]];
    const place = [
      h("h3", { class: "cr-h" }, "OVERLAY"),
      h("div", { class: "sb-props" },
        field("X", h("input", { type: "number", value: String(Math.round(f.x)), onchange: (ev) => setMove({ x: num(ev.target.value, null) }) })),
        field("Y", h("input", { type: "number", value: String(Math.round(f.y)), onchange: (ev) => setMove({ y: num(ev.target.value, null) }) })),
        field("SCALE", h("input", { type: "number", step: "0.05", min: "0.25", max: "4", value: String(mv.scale ?? 1),
          onchange: (ev) => setMove({ scale: num(ev.target.value, 1) === 1 ? null : num(ev.target.value, 1) }) }),
          "Draws the whole overlay this many times its size, on every theme.")),
      h("div", { class: "cr-actions" }, presets.map(([label, x, y]) => btn(label, "ghost", () => setMove({ x: Math.round(x), y: Math.round(y) }))),
        btn("BACK TO ITS PLACE", "ghost", () => { st.edits.move = {}; redraw(); })),
    ];
    put(side, boardsBox(), place, chosen(), coloursBox(), textBox(), texturesBox());
  }

  const OWN_SIZE = "In the overlay's own size, before SCALE.";   // a piece's own edits don't change with SCALE
  function chosen() {
    const sc = st.scene;
    const n = st.sel ? sc.nodes.find((x) => x.key === st.sel) : null;
    if (!n) return [h("h3", { class: "cr-h" }, "CHOSEN PIECE"), h("p", { class: "field-hint" }, "Click a piece on the screen to change it.")];
    const tex = n.texture ? sc.textures[n.texture] : null;
    const every = st.everyPiece && tex && tex.name;
    const own = sc.frame ? sc.frame.key.split(":")[0] : "";
    // edits are kept in the game's own terms (n.edit: a scaled copy's piece names its original; values unscaled)
    const same = every ? [...new Set(sc.nodes.filter((x) => x.texture === n.texture).map((x) => x.edit || x.key))] : [n.edit || n.key];
    const asRule = every && same.every((k) => k.startsWith(own + ":"));
    const e = asRule ? pieceRule(tex.name) : nodeEdit(n.edit || n.key);
    const set = (k, v) => {
      const targets = asRule ? [e] : same.map(nodeEdit);
      for (const x of targets) { if (v === null || v === undefined || v === "") delete x[k]; else x[k] = v; }
      tidy();
      redraw();
    };
    const colourNow = e.color || hex(n.colour);
    const box = [
      h("h3", { class: "cr-h" }, "CHOSEN PIECE"),
      h("p", { class: "cr-badge" }, n.kind.toUpperCase() + (tex && tex.name ? " · " + tex.name : n.logo ? " · team logo" : n.kind === "image" ? " · plain box" : "")),
      tex && tex.name ? h("label", { class: "sb-check" }, h("input", { type: "checkbox", checked: st.everyPiece,
        onchange: (ev) => { st.everyPiece = ev.target.checked; renderSide(); } }), "Change every piece with this texture") : null,
      h("div", { class: "sb-props" },
        field("COLOUR", h("input", { type: "color", value: colourNow, onchange: (ev) => set("color", ev.target.value) }),
          "Tints the piece: white takes the colour exactly, grey takes it darker."),
        field("OPACITY", h("input", { type: "range", min: "0", max: "100", value: String(e.opacity ?? Math.round(n.colour[3] / 2.55)),
          onchange: (ev) => set("opacity", +ev.target.value) })),
        field("MOVE X", h("input", { type: "number", value: String(e.dx || 0), onchange: (ev) => set("dx", num(ev.target.value, 0) || null) }), OWN_SIZE),
        field("MOVE Y", h("input", { type: "number", value: String(e.dy || 0), onchange: (ev) => set("dy", num(ev.target.value, 0) || null) }), OWN_SIZE),
        field("SIZE", h("input", { type: "number", step: "0.05", min: "0.05", max: "8", value: String(e.size || 1),
          onchange: (ev) => set("size", num(ev.target.value, 1) === 1 ? null : num(ev.target.value, 1)) }))),
      h("div", { class: "cr-actions" },
        asRule ? btn("HIDE", "ghost", () => set("opacity", 0), "Takes every piece with this texture off the screen.")
          : btn(e.hide ? "SHOW" : "HIDE", "ghost", () => set("hide", e.hide ? null : true), "Takes the piece off the screen."),
        tex && tex.name && tex.index !== null ? btn("REPLACE PNG", "ghost", () => replacePng(tex), "Draws a picture of your own in place of this texture, everywhere the theme uses it.") : null,
        tex && tex.mine ? btn("PUT BACK THE ORIGINAL PICTURE", "ghost", () => putBack(tex)) : null,
        btn("BACK TO DEFAULT", "ghost", () => {
          if (asRule) st.edits.pieces = st.edits.pieces.filter((r) => r !== e);
          else st.edits.nodes = st.edits.nodes.filter((x) => !same.includes(`${x.asset}:${x.node}`));
          redraw();
        }, "Undoes every change to this piece.")),
    ];
    if (n.kind === "text" && !every) {
      box.push(h("h3", { class: "cr-h" }, "ITS TEXT"), h("div", { class: "sb-props" },
        field("FONT", h("select", { onchange: (ev) => set("font", +ev.target.value) }, fontOptions(e.font ?? n.font))),
        field("TEXT SIZE", h("input", { type: "number", min: "1", max: "400", value: String(e.text_size ?? Math.round((n.size / (n.scaled || 1)) * 100) / 100),
          onchange: (ev) => set("text_size", num(ev.target.value, null)) }), OWN_SIZE),
        field("OUTLINE", h("input", { type: "color", value: e.outline ? e.outline.slice(0, 7) : hex(n.outline || [0, 0, 0]),
          onchange: (ev) => set("outline", ev.target.value) }))),
      h("div", { class: "cr-actions" }, ["left", "centre", "right"].map((al, i) =>
        btn(al.toUpperCase(), (e.align ? e.align === al : n.align === i) ? "mint" : "ghost", () => set("align", al))),
        importButton(e.font ?? n.font)));
    }
    return box;
  }

  function coloursBox() {
    const sc = st.scene;
    const counts = new Map();
    for (const n of sc.nodes) {
      if ((n.kind !== "image" && n.kind !== "text") || n.colour[3] === 0 || n.logo) continue;
      const c = hex(n.colour);
      counts.set(c, (counts.get(c) || 0) + 1);
    }
    const chips = [...counts.entries()].sort((a, b) => b[1] - a[1]).slice(0, 12);
    const rules = st.edits.colours;
    return [h("h3", { class: "cr-h" }, "COLOURS"),
      h("p", { class: "field-hint" }, "Click a colour to change every piece painted in it."),
      h("div", { class: "sb-chips" }, chips.map(([c, count]) => {
        const input = h("input", { type: "color", value: c, class: "sb-chip-in", "aria-label": `Change ${c}`,
          onchange: (ev) => { rules.push({ from: c, to: ev.target.value }); redraw(); } });
        return h("label", { class: "sb-chip", title: `${c}: ${count} pieces`, style: { background: c } }, input);
      })),
      rules.length ? h("div", { class: "sb-rules" }, rules.map((r, i) => h("div", { class: "sb-rule" },
        h("span", { class: "sb-dot", style: { background: r.from } }), " → ",
        h("span", { class: "sb-dot", style: { background: r.to || r.from } }), " ",
        btn("REMOVE", "ghost", () => { rules.splice(i, 1); redraw(); })))) : null];
  }

  function textBox() {
    const t = st.edits.text;
    const set = (k, v) => { if (v === null || v === "" || v === undefined) delete t[k]; else t[k] = v; redraw(); };
    return [h("h3", { class: "cr-h" }, "ALL TEXT"),
      h("div", { class: "sb-props" },
        field("SIZE", h("input", { type: "number", step: "0.05", min: "0.1", max: "8",
          value: t.size ? String(t.size).replace(/^x/, "") : "1",
          onchange: (ev) => set("size", num(ev.target.value, 1) === 1 ? null : "x" + num(ev.target.value, 1)) }), "Every text box this many times its size."),
        field("FONT", h("select", { onchange: (ev) => set("font", ev.target.value === "" ? null : +ev.target.value) },
          h("option", { value: "" }, "Their own"), fontOptions(t.font))),
        field("COLOUR", h("input", { type: "color", value: t.color || "#ffffff", onchange: (ev) => set("color", ev.target.value) }))),
      Object.keys(t).length ? h("div", { class: "cr-actions" }, btn("BACK TO DEFAULT", "ghost", () => { st.edits.text = {}; redraw(); })) : null,
      importedBox()];
  }

  function texturesBox() {
    const sc = st.scene;
    const list = Object.entries(sc.textures).filter(([, t]) => t.name).sort((a, b) => a[1].name.localeCompare(b[1].name));
    return [h("h3", { class: "cr-h" }, "ITS TEXTURES"),
      h("div", { class: "cr-list sb-texlist", role: "list" }, list.map(([hx, t]) => h("button", { type: "button",
        class: "cr-row" + (t.mine ? " on" : ""), onclick: () => {
          const n = sc.nodes.find((x) => x.texture === hx);
          if (n) { st.sel = n.key; st.everyPiece = true; renderSide(); paint(); }
        } }, h("span", { class: "cr-row-name" }, t.name), h("span", { class: "cr-row-sub" }, `${t.width}×${t.height}${t.mine ? " · yours" : ""}`))))];
  }

  async function replacePng(tex) {
    const file = await shared().pickFile("image/png,image/jpeg,image/webp");
    if (!file) return;
    try {
      const upload = await shared().upload(file, true);
      const r = await api(C + "tex/replace", { path: st.scene.pack, name: tex.name, upload });
      if (!r.ok) { toast(r.data.error, true); return; }
      toast(`Saved in ${r.data.mod}; it goes into the game at your next Play.`);
      for (const k of [...st.images.keys()]) if (k.endsWith("#mine")) st.images.delete(k);
      loadTheme();
    } catch (err) { toast(err.message, true); }
  }
  async function putBack(tex) {
    const r = await api(C + "tex/put-back", { path: st.scene.pack, name: tex.name });
    if (!r.ok) { toast(r.data.error, true); return; }
    for (const k of [...st.images.keys()]) if (k.endsWith("#mine")) st.images.delete(k);
    redraw();
  }

  // ---- imported fonts (phase 7c) ----------------------------------------------------------------------------------
  // IMPORT FONT… draws a .ttf/.otf into the game's font sheet in place of one game font (fonts/import into the
  // Saving-to mod, or design/font for a design's own "fonts"). The preview draws text in an imported font with a
  // FontFace of the same file.
  async function loadFonts() {
    const r = await get("fonts", { theme: st.theme });
    st.fonts = r.ok ? r.data : null;
    for (const [url, entry] of st.faces) if (entry.failed) st.faces.delete(url);   // tried again
    if (st.scene) { renderSide(); paint(); }
  }
  const designFonts = () => (st.mode === "design" && st.design && st.design.fonts) || {};
  function importedName(i) {
    const d = designFonts()[String(i)];
    if (d) return d;
    const m = st.fonts && st.fonts.imported.find((f) => f.font === i);
    return m ? m.family : null;
  }
  function fontOptions(selected) {
    return Array.from({ length: FONTS }, (_, i) => {
      const name = importedName(i);
      return h("option", { value: i, selected: i === selected }, `Game font ${i}` + (name ? ` · ${name}` : ""));
    });
  }
  /** The CSS family to draw game font `i` with in the preview: its imported font once loaded, else null. */
  function faceFor(i) {
    const d = designFonts()[String(i)];
    const m = !d && st.fonts && st.fonts.imported.find((f) => f.font === i && !f.missing);
    if (!d && !m) return null;
    const url = d ? C + "scoreboards/fonts/design-file?" + new URLSearchParams({ design: st.design.name, name: d, v: String(st.fontStamp || 0) })
      : C + "scoreboards/fonts/file?" + new URLSearchParams({ theme: st.theme, name: m.name, v: m.stamp || "" });
    const known = st.faces.get(url);
    if (known) return known.ready ? known.family : null;
    const family = "sbfont" + st.faces.size;
    const entry = { family, ready: false };
    st.faces.set(url, entry);
    if (window.FontFace) {
      new FontFace(family, `url("${url}")`).load().then((face) => {
        document.fonts.add(face);
        entry.ready = true;
        paint();
      }, () => { entry.failed = true; });
    }
    return null;
  }
  function importButton(current) {
    return btn("IMPORT FONT…", "ghost", () => importFont(current),
      "Puts your own font file in the game instead of this game font.");
  }
  async function importFont(current) {
    const file = await shared().pickFile(".ttf,.otf");
    if (!file) return;
    let data;
    try { data = await readFile(file); } catch (err) { toast(err.message, true); return; }
    const list = (st.fonts && st.fonts.fonts) || [];
    if (!list.length) { toast("The game's font file can't be read, so fonts can't be imported.", true); return; }
    const pick = h("select", { id: "sb-font-pick" }, list.map((f) => h("option", { value: f.font, selected: f.font === current },
      `Game font ${f.font}` + (f.caps ? " · capitals only" : "") + (importedName(f.font) ? ` · now ${importedName(f.font)}` : ""))));
    const design = st.mode === "design";
    dialog("IMPORT FONT", [
      h("p", { class: "modal-text" }, `Puts ${file.name} in the game instead of the game font you pick. Anything drawn in that game font, on menus too, switches to it.`),
      h("div", { class: "field" }, h("label", { for: "sb-font-pick" }, "IN PLACE OF"), pick),
      h("p", { class: "field-hint" }, design ? "It is kept with this design and goes into your mod when you save the design."
        : "It goes into the mod named below the screen's top bar, and into the game at your next Play.")],
    [{ label: "IMPORT", kind: "mint", submit: true }, { label: "CANCEL", onclick: (close) => close() }],
    async () => {
      const font = +pick.value;
      const name = file.name.replace(/[^A-Za-z0-9 _.()+-]/g, "_");
      const r = design ? await post("design/font", { design: st.design, font, name, data })
        : await post("fonts/import", { theme: st.theme, font, name, data });
      if (!r.ok) { toast(r.data.error, true); return; }
      $("modal").hidden = true;
      $("modal").replaceChildren();
      const notes = (r.data.notes || []).join(" ");
      if (design) {
        st.design.fonts = Object.assign({}, st.design.fonts, { [String(font)]: r.data.name });
        st.fontStamp = (st.fontStamp || 0) + 1;   // a font imported again under its old name is drawn anew
        toast(`${r.data.family} takes the place of game font ${font} in this design.` + (notes ? " " + notes : ""));
        changed();
      } else {
        const room = r.data.room >= 9 ? "at least 9" : String(r.data.room);
        toast(`${r.data.family} takes the place of game font ${font} at your next Play. Beside the fonts your switched-on mods bring, the game's font sheet has room for ${room} more like it.` + (notes ? " " + notes : ""));
        await loadFonts();
        redraw();
      }
    });
  }
  function importedBox() {
    const mine = (st.fonts && st.fonts.imported) || [];
    return [h("h3", { class: "cr-h" }, "IMPORTED FONTS"),
      mine.length ? h("div", { class: "cr-list", role: "list" }, mine.map((f) => h("div", { class: "cr-row", role: "listitem" },
        h("span", { class: "cr-row-name" }, f.family), h("span", { class: "cr-row-sub" }, `in place of game font ${f.font}` + (f.missing ? " · its file is missing" : "")),
        btn("TAKE OUT", "ghost", async () => {
          const r = await post("fonts/remove", { theme: st.theme, font: f.font });
          if (!r.ok) { toast(r.data.error, true); return; }
          toast(`Game font ${f.font} gets its own letters back at your next Play.`);
          await loadFonts();
        }, "Gives this game font its own letters back."))))
        : h("p", { class: "field-hint" }, "No font of your own yet; pick a text box and press IMPORT FONT…."),
      h("div", { class: "cr-actions" }, importButton(st.edits.text.font ?? 0))];
  }


  // ---- designs built from nothing (phase 7b) ---------------------------------------------------------------------
  // A design (MTSM's design file: pieces of boxes, images, text with live data, logos, team colours, switches and
  // groups) is edited here as plain data in st.design and drawn by compiling it into the game's layout on the
  // server (design/draw). st.dsel is the chosen piece's path: indexes down the lists, a switch's looks counting as
  // lists after the piece ([2, 0, 1] = look 0's second piece of piece 2).
  const KINDS = ["box", "image", "text", "logo", "team", "tint", "switch", "group"];
  const SIDES = ["away", "home", "batting", "fielding", "card"];
  // how the rule compares, in our own words: equal, not equal, then the four sizes
  const OPS = [["==", "equals"], ["!=", "differs from"], [">", "above"], [">=", "is at least"], ["<", "below"], ["<=", "no more than"]];
  const kindOf = (p) => (p && p.tint !== undefined ? "tint" : KINDS.find((k) => p && p[k] !== undefined));
  const SCREEN_WORDS = { PresIntroStartingLineup: "starting lineup screen", PresFSDueUp: "due-up screen" };
  const isCards = () => /^PRESOSDS/.test(st.theme);
  const isBoard = () => /^BOARD:/.test(st.theme);
  const screenLabel = () => {
    const t = st.themes.find((x) => x.id === st.theme) || (st.screens ? st.screens.broadcast.find((x) => x.id === st.theme) : null);
    return t ? t.label : st.theme;
  };

  function childLists(p) {
    const k = kindOf(p);
    if (k === "group") return [p.group];
    if (k === "tint") return [p.group || (p.group = [])];
    if (k === "switch") return p.looks;
    return [];
  }
  function listAt(path) {   // the list that holds the piece at path, and its index in it
    let items = st.design.pieces;
    for (let i = 0; i < path.length - 1; i += 2) items = childLists(items[path[i]])[path[i + 1]];
    return [items, path[path.length - 1]];
  }
  function pieceAt(path) {
    if (!path || !path.length) return null;
    const [items, i] = listAt(path);
    return items ? items[i] : null;
  }
  function designKey(path) {
    if (!path || !st.scene || !st.scene.design_pieces) return null;
    const want = path.join(",");
    for (const [k, p] of Object.entries(st.scene.design_pieces)) if (p.join(",") === want) return k;
    return null;
  }
  function walkDesign(items, path, fn) {
    items.forEach((p, i) => {
      fn(p, path.concat(i));
      childLists(p).forEach((inner, li) => walkDesign(inner, path.concat(i, li), fn));
    });
  }

  function useDesign(d, theme) {
    st.mode = "design";
    st.design = JSON.parse(JSON.stringify(d));
    if (theme) st.theme = theme;
    st.dsel = null;
    st.forced = {};
    st.entrance = null;
    renderTop();
    renderGame();
    redraw();
  }
  function leaveDesign() {
    st.mode = "layout";
    st.design = null;
    st.graph = false;
    graphBox.hidden = true;
    canvas.hidden = false;
    loadTheme();
  }

  function stylesMenu() {
    const s = st.starters;
    if (!s) return null;
    const pick = h("select", { "aria-label": "Styles", class: "sb-styles", onchange: (ev) => {
      const v = ev.target.value;
      ev.target.value = "";
      if (v === "open") return openDesignFile();
      if (v === "blank") return useDesign(s.blank, st.themes.some((t) => t.id === st.theme) ? st.theme : "THEME1");
      const [group, i] = v.split(":");
      const item = s[group][+i];
      if (group === "cards") {
        const pack = isCards() ? st.theme : "PRESOSDS1";
        return useDesign(item.design, pack);
      }
      useDesign(item.design, st.themes.some((t) => t.id === st.theme) ? st.theme : "THEME1");
    } },
    h("option", { value: "" }, "STYLES…"),
    h("option", { value: "blank" }, "New Blank Design"),
    h("optgroup", { label: "Designs" }, s.designs.map((d, i) => h("option", { value: `designs:${i}` }, d.name))),
    h("optgroup", { label: "Broadcast cards" }, s.cards.map((d, i) => h("option", { value: `cards:${i}` }, d.name))),
    h("option", { value: "open" }, "Open a Design File…"));
    return h("label", { class: "sb-field" }, pick);
  }

  function renderDesignTop(themeSel) {
    put(top, h("div", { class: "sb-bar" },
      h("label", { class: "sb-field" }, "SCREEN ", themeSel),
      stylesMenu(),
      btn("SAVE TO MY MOD", "mint", saveDesignToMod, "Saves the design into the mod named below; it goes into the game at your next Play."),
      btn("SAVE DESIGN…", "ghost", saveDesignFile, "Writes the design to a file you can open again or send to someone."),
      st.themes.some((t) => t.id === st.theme) ? btn("MAKE A PACKAGE…", "ghost", makePackage, "Makes one mod with this design, every ballpark's boards and the broadcast screens in its colours.") : null,
      btn("LEAVE THE DESIGN", "ghost", leaveDesign, "Goes back to the game's own scorebug.")),
    h("p", { class: "field-hint" }, `This design takes the place of ${st.design.replaces ? `the ${SCREEN_WORDS[st.design.replaces] || st.design.replaces} of ` : ""}${screenLabel()}${st.design.replaces ? "" : "'s scorebug"} when it is in the game.`));
  }

  function readFile(file) {
    return new Promise((ok, fail) => {
      const r = new FileReader();
      r.onload = () => ok(String(r.result).replace(/^data:[^,]*,/, ""));
      r.onerror = () => fail(new Error("That file can't be read."));
      r.readAsDataURL(file);
    });
  }
  async function openDesignFile() {
    const file = await shared().pickFile(".json,.mtsbug");
    if (!file) return;
    try {
      const r = await post("design/open", { name: file.name, data: await readFile(file) });
      if (!r.ok) { toast(r.data.error, true); return; }
      if (r.data.note) noticeDialog("OPENED", [r.data.note]);
      const d = r.data.design;
      useDesign(d, d.replaces ? (isCards() ? st.theme : "PRESOSDS1") : (st.themes.some((t) => t.id === st.theme) ? st.theme : "THEME1"));
    } catch (err) { toast(err.message, true); }
  }
  async function saveDesignFile() {
    const r = await post("design/bundle", { design: st.design });
    if (!r.ok) { toast(r.data.error, true); return; }
    const own = JSON.stringify(st.design).includes(".png\"");
    const download = (name, blob) => {
      const a = h("a", { href: URL.createObjectURL(blob), download: name });
      document.body.append(a);
      a.click();
      setTimeout(() => { URL.revokeObjectURL(a.href); a.remove(); }, 1000);
    };
    if (own) {
      const bytes = Uint8Array.from(atob(r.data.data), (c) => c.charCodeAt(0));
      download(r.data.name, new Blob([bytes], { type: "application/zip" }));
    } else {
      download(r.data.name.replace(/\.mtsbug$/, ".json"), new Blob([JSON.stringify(st.design, null, 1)], { type: "application/json" }));
    }
  }
  async function saveDesignToMod() {
    const r = await post("design/save", { theme: st.theme, design: st.design });
    if (!r.ok) { toast(r.data.error, true); return; }
    toast(`Saved in ${r.data.mod}; it goes into the game at your next Play.`);
  }
  function makePackage() {
    dialog("MAKE A PACKAGE", [h("p", { class: "modal-text" }, "Makes one mod with this design, every ballpark's boards and the broadcast screens repainted in its colours."),
      dialogField("sb-pkg-name", "Name", st.design.name.replace(/^SMM_/, "")),
      h("label", { class: "sb-check" }, h("input", { type: "checkbox", id: "sb-pkg-keep", checked: true }), "Keep each park's own colour"),
      h("label", { class: "sb-check" }, h("input", { type: "checkbox", id: "sb-pkg-font" }), "Give the boards the design's font")],
    [{ label: "MAKE", kind: "mint", submit: true }, { label: "CANCEL", onclick: (close) => close() }],
    async () => {
      const r = await post("package", { theme: st.theme, design: st.design, name: $("sb-pkg-name").value,
        keep: $("sb-pkg-keep").checked, font: $("sb-pkg-font").checked });
      if (!r.ok) { toast(r.data.error, true); return; }
      modalClose();
      toast(`Made the mod ${r.data.mod} with ${r.data.parks} ballparks${r.data.mod_on ? "; it is on" : ""}.`);
      if (r.data.notes && r.data.notes.length) noticeDialog("PACKAGE", r.data.notes);
    });
  }

  // the right-hand column of a design: layers, chosen piece, rule and motion, colours
  function changed() { renderSide(); redraw(); }
  function newPiece(kind) {
    const w = st.design.size[0], hh = st.design.size[1];
    const at = [10, 6, Math.min(160, w - 20), Math.max(20, hh - 12)];
    return { box: { box: at, color: "#ffffff" }, text: { text: "TEXT", at, size: 24, color: "#ffffff" },
      logo: { logo: "home", kind: 2, at: [10, 4, hh - 8, hh - 8] }, team: { team: "home", at },
      group: { group: [], at } }[kind];
  }
  function addPiece(p) {
    let items = st.design.pieces, base = [];
    const sel = pieceAt(st.dsel);
    const k = kindOf(sel);
    if (sel && (k === "group" || k === "tint")) { items = childLists(sel)[0]; base = st.dsel.concat(0); }
    else if (sel && st.dsel.length > 1) { items = listAt(st.dsel)[0]; base = st.dsel.slice(0, -1); }
    items.push(p);
    st.dsel = base.concat(items.length - 1);
    changed();
  }
  async function addImage() {
    const file = await shared().pickFile("image/png");
    if (!file) return;
    try {
      const r = await post("design/picture", { design: st.design, name: file.name.replace(/[^A-Za-z0-9_. -]/g, "_"), data: await readFile(file) });
      if (!r.ok) { toast(r.data.error, true); return; }
      st.images.delete("own#" + st.design.name + "#" + r.data.picture);
      addPiece({ image: r.data.picture, at: [0, 0, st.design.size[0], st.design.size[1]] });
    } catch (err) { toast(err.message, true); }
  }

  function layersBox() {
    const rows = [];
    walkDesign(st.design.pieces, [], (p, path) => {
      const depth = Math.floor(path.length / 2);
      const k = kindOf(p);
      const label = p.name || (k === "text" ? `“${p.text}”` : k === "image" ? p.image : k === "switch" ? p.switch : k);
      const on = st.dsel && st.dsel.join(",") === path.join(",");
      rows.push(h("button", { type: "button", class: "cr-row" + (on ? " on" : ""), style: { paddingLeft: 8 + depth * 14 + "px" },
        onclick: () => { st.dsel = path; renderSide(); paint(); },
        ondblclick: () => { const n = prompt("Name this layer", p.name || ""); if (n !== null) { if (n) p.name = n.slice(0, 60); else delete p.name; changed(); } } },
        h("span", { class: "cr-row-name" }, label), h("span", { class: "cr-row-sub" }, (p.when ? "rule · " : "") + (p.enter ? "motion · " : "") + k)));
    });
    const move = (d) => () => {
      if (!st.dsel) return;
      const [items, i] = listAt(st.dsel);
      const j = i + d;
      if (j < 0 || j >= items.length) return;
      [items[i], items[j]] = [items[j], items[i]];
      st.dsel = st.dsel.slice(0, -1).concat(j);
      changed();
    };
    return [h("h3", { class: "cr-h" }, "LAYERS"),
      h("p", { class: "field-hint" }, "Back to front. Double-click a layer to name it."),
      h("div", { class: "cr-actions" },
        btn("+ BOX", "ghost", () => addPiece(newPiece("box"))), btn("+ TEXT", "ghost", () => addPiece(newPiece("text"))),
        btn("+ LOGO", "ghost", () => addPiece(newPiece("logo"))), btn("+ TEAM COLOUR", "ghost", () => addPiece(newPiece("team"))),
        btn("+ IMAGE", "ghost", addImage, "Adds a PNG of your own."), btn("+ GROUP", "ghost", () => addPiece(newPiece("group")))),
      h("div", { class: "cr-list sb-texlist", role: "list" }, rows),
      h("div", { class: "cr-actions" },
        btn("MOVE BACK", "ghost", move(-1)), btn("MOVE FORWARD", "ghost", move(1)),
        btn("COPY", "ghost", () => { const p = pieceAt(st.dsel); if (p) addPiece(JSON.parse(JSON.stringify(p))); }),
        btn("DELETE", "ghost", () => {
          if (!st.dsel) return;
          const [items, i] = listAt(st.dsel);
          items.splice(i, 1);
          st.dsel = null;
          changed();
        }))];
  }

  function rectFields(p) {
    const key = p.box ? "box" : "at";
    const r = p[key] || [0, 0, st.design.size[0], st.design.size[1]];
    const set = (i) => (ev) => { const v = [...r]; v[i] = Math.round(num(ev.target.value, v[i])); p[key] = v; changed(); };
    return ["X", "Y", "W", "H"].map((label, i) => field(label, h("input", { type: "number", value: String(r[i]), onchange: set(i) })));
  }

  function lineUp(p, how) {
    const key = p.box ? "box" : "at";
    const r = [...(p[key] || [0, 0, 0, 0])];
    const parent = st.dsel.length > 1 ? pieceAt(st.dsel.slice(0, -2)) : null;
    const box = parent ? (parent.box || parent.at || [0, 0, ...st.design.size]) : [0, 0, ...st.design.size];
    const pw = box[2], ph = box[3];
    if (how === "left") r[0] = 0; else if (how === "centre") r[0] = Math.round((pw - r[2]) / 2); else if (how === "right") r[0] = pw - r[2];
    else if (how === "top") r[1] = 0; else if (how === "middle") r[1] = Math.round((ph - r[3]) / 2); else r[1] = ph - r[3];
    p[key] = r;
    changed();
  }

  function chosenPiece() {
    const p = pieceAt(st.dsel);
    if (!p) return [h("h3", { class: "cr-h" }, "CHOSEN PIECE"), h("p", { class: "field-hint" }, "Pick a layer or click a piece on the screen.")];
    const k = kindOf(p);
    const setv = (key, v) => { if (v === null || v === "" || v === undefined) delete p[key]; else p[key] = v; changed(); };
    const out = [h("h3", { class: "cr-h" }, "CHOSEN PIECE"), h("p", { class: "cr-badge" }, k.toUpperCase()),
      h("div", { class: "sb-props" }, rectFields(p),
        k !== "logo" && k !== "switch" ? field("COLOUR", h("input", { type: "color", value: p.color || "#ffffff", onchange: (ev) => setv("color", ev.target.value) })) : null,
        field("OPACITY", h("input", { type: "range", min: "0", max: "100", value: String(p.opacity ?? 100), onchange: (ev) => setv("opacity", +ev.target.value === 100 ? null : +ev.target.value) }))),
      h("div", { class: "cr-actions" }, ["left", "centre", "right", "top", "middle", "bottom"].map((how) =>
        btn(how.toUpperCase(), "ghost", () => lineUp(p, how), `Lines the piece up with the ${how} of what it sits in.`)))];
    if (k === "text") {
      out.push(h("div", { class: "sb-props" },
        field("WORDS", h("input", { type: "text", value: p.text, onchange: (ev) => { p.text = ev.target.value; changed(); } }), "Put ^d0^ where a live value goes."),
        field("DATA", h("input", { type: "text", value: (p.data || []).join("; "), onchange: (ev) => {
          const v = ev.target.value.split(";").map((x) => x.trim()).filter(Boolean);
          setv("data", v.length ? v : null);
        } }), "Write the data in the order of ^d0^, ^d1^… with a ; between two of them."),
        field("TEXT SIZE", h("input", { type: "number", min: "1", max: "400", value: String(p.size ?? 24), onchange: (ev) => setv("size", num(ev.target.value, 24)) })),
        field("FONT", h("select", { onchange: (ev) => setv("font", ev.target.value === "" ? null : +ev.target.value) },
          h("option", { value: "" }, "The game's usual"), fontOptions(p.font)))),
      h("div", { class: "cr-actions" }, ["left", "centre", "right"].map((al) =>
        btn(al.toUpperCase(), (p.align || "centre") === al ? "mint" : "ghost", () => setv("align", al))),
        importButton(p.font ?? 0)));
    }
    if (k === "logo" || k === "team" || k === "tint") {
      out.push(h("div", { class: "sb-props" },
        field("TEAM", h("select", { onchange: (ev) => { p[k] = ev.target.value; changed(); } }, SIDES.map((s) => h("option", { value: s, selected: p[k] === s }, s)))),
        k === "logo" ? field("LOGO SET", h("select", { onchange: (ev) => setv("kind", +ev.target.value) },
          [[1, "Wordmark"], [2, "Flat"], [3, "Large 3D"], [4, "Tile"], [5, "Large flat"]].map(([v, l]) => h("option", { value: v, selected: (p.kind || 2) === v }, l))))
          : field("SHADE", h("select", { onchange: (ev) => setv("shade", +ev.target.value || null) },
            h("option", { value: 0, selected: !p.shade }, "Main colour"), h("option", { value: 1, selected: p.shade === 1 }, "Second colour")))));
    }
    if (k === "switch") {
      out.push(h("div", { class: "sb-props" },
        field("QUERY", h("input", { type: "text", value: p.switch, onchange: (ev) => { p.switch = ev.target.value; changed(); } }), "Look 1 shows while it answers 0, look 2 for 1…"),
        field("LOOKS", h("input", { type: "number", min: "1", max: "32", value: String(p.looks.length), onchange: (ev) => {
          const n = Math.max(1, Math.min(32, num(ev.target.value, 1)));
          while (p.looks.length < n) p.looks.push([]);
          p.looks.length = n;
          changed();
        } }))));
    }
    if (k === "group") out.push(h("label", { class: "sb-check" }, h("input", { type: "checkbox", checked: !!p.clip, onchange: (ev) => setv("clip", ev.target.checked || null) }), "Cut off what sticks out"));
    out.push(dataPicker(p));
    return out;
  }

  function dataPicker(p) {
    const list = st.starters ? st.starters.data : [];
    return h("label", { class: "sb-field" }, "ADD LIVE DATA ", h("select", { onchange: (ev) => {
      const q = ev.target.value;
      ev.target.value = "";
      if (!q) return;
      if (kindOf(p) === "text") {
        p.data = (p.data || []).concat(q);
        p.text = (p.text === "TEXT" ? "" : p.text + " ") + `^d${p.data.length - 1}^`;
        changed();
      } else {
        addPiece({ text: "^d0^", data: [q], at: [0, 0, 120, 30], size: 24, color: "#ffffff" });
      }
    } }, h("option", { value: "" }, "Pick…"), list.map((d) => h("option", { value: d.query, title: d.query }, d.name + (d.proven ? "" : " (not tried on a scorebug)")))));
  }

  function ruleBox() {
    const p = pieceAt(st.dsel);
    if (!p) return [];
    const rules = p.when ? (p.when.all || p.when.any || [p.when]) : [];
    const joiner = p.when && p.when.any ? "any" : "all";
    const store = (list, how) => {
      if (!list.length) delete p.when;
      else p.when = list.length === 1 ? list[0] : { [how]: list };
      changed();
    };
    const row = (r, i) => h("div", { class: "sb-rule" },
      h("input", { type: "text", value: r.data, class: "sb-q", "aria-label": "Data", onchange: (ev) => { r.data = ev.target.value; store(rules, joiner); } }),
      h("select", { onchange: (ev) => { r.is = ev.target.value; store(rules, joiner); } }, OPS.map(([v, l]) => h("option", { value: v, selected: r.is === v }, l))),
      h("input", { type: "number", min: "0", value: String(r.value), class: "sb-num", onchange: (ev) => { r.value = Math.max(0, num(ev.target.value, 0)); store(rules, joiner); } }),
      btn("REMOVE", "ghost", () => { rules.splice(i, 1); store(rules, joiner); }));
    const e = p.enter;
    const setE = (k, v) => { p.enter = Object.assign({ from: [0, 0], fade: true, frames: 20, delay: 0 }, p.enter, { [k]: v }); changed(); };
    return [h("h3", { class: "cr-h" }, "RULE AND MOTION"),
      h("p", { class: "field-hint" }, "Draws the piece only while the rule is true, for example SCORER OUTS is at least 1."),
      rules.map(row),
      h("div", { class: "cr-actions" },
        btn(rules.length ? "+ AND" : "+ RULE", "ghost", () => { rules.push({ data: "SCORER OUTS", is: ">=", value: 1 }); store(rules, "all"); }),
        rules.length ? btn("+ OR", "ghost", () => { rules.push({ data: "IG BALLS", is: "==", value: 3 }); store(rules, "any"); }) : null),
      h("div", { class: "sb-props" },
        field("ARRIVES", h("select", { onchange: (ev) => {
          const v = ev.target.value;
          if (v === "") { delete p.enter; changed(); return; }
          const h0 = Math.max(24, st.design.size[1]);   // a rise or drop of the design's own height
          const from = { fade: [0, 0], left: [-60, 0], right: [60, 0], up: [0, h0], down: [0, -h0] }[v];
          setE("from", from);
        } }, [["", "Just there"], ["fade", "Fades in"], ["left", "Slides in from the left"], ["right", "Slides in from the right"],
          ["up", "Rises from below"], ["down", "Drops from above"]].map(([v, l]) => h("option", { value: v, selected: v === entranceKind(e) }, l)))),
        e ? field("FRAMES", h("input", { type: "number", min: "1", max: "600", value: String(e.frames ?? 20), onchange: (ev) => setE("frames", Math.max(1, num(ev.target.value, 20))) }), "60 frames are one second.") : null,
        e ? field("WAIT", h("input", { type: "number", min: "0", max: "600", value: String(e.delay ?? 0), onchange: (ev) => setE("delay", Math.max(0, num(ev.target.value, 0))) })) : null)];
  }
  function entranceKind(e) {
    if (!e) return "";
    const [dx, dy] = e.from || [0, 0];
    return dx < 0 ? "left" : dx > 0 ? "right" : dy > 0 ? "up" : dy < 0 ? "down" : "fade";
  }

  function designColours() {
    const counts = new Map();
    walkDesign(st.design.pieces, [], (p) => { if (p.color) counts.set(p.color.toLowerCase(), (counts.get(p.color.toLowerCase()) || 0) + 1); });
    const tc = st.design.team_colors || {};
    return [h("h3", { class: "cr-h" }, "COLOURS OF THE DESIGN"),
      h("p", { class: "field-hint" }, "Click a colour to change it everywhere in the design."),
      h("div", { class: "sb-chips" }, [...counts.entries()].sort((a, b) => b[1] - a[1]).map(([c, n]) =>
        h("label", { class: "sb-chip", title: `${c}: ${n} pieces`, style: { background: c } },
          h("input", { type: "color", value: c, class: "sb-chip-in", "aria-label": `Change ${c}`, onchange: (ev) => {
            walkDesign(st.design.pieces, [], (p) => { if (p.color && p.color.toLowerCase() === c) p.color = ev.target.value; });
            changed();
          } })))),
      h("div", { class: "sb-props" },
        field("TEAM COLOURS", h("input", { type: "text", value: Object.entries(tc).map(([k, v]) => `${k}=${v}`).join(", "),
          placeholder: "HOU=#eb6e1f, SD CC=#1d2a5e", onchange: (ev) => {
            const out = {}, unread = [];
            for (const part of ev.target.value.split(",")) {
              if (!part.trim()) continue;
              const m = part.trim().match(/^([A-Za-z]{2,4}(?: [Cc][Cc])?)\s*=\s*(#[0-9a-fA-F]{6})$/);
              if (m) out[m[1].toUpperCase()] = m[2].toLowerCase(); else unread.push(part.trim());
            }
            if (unread.length) {   // say what was left out instead of dropping it quietly
              toast(`The manager couldn't read ${unread.map((u) => `“${u}”`).join(", ")}; write each as HOU=#eb6e1f.`, true);
              return;
            }
            if (Object.keys(out).length) st.design.team_colors = out; else delete st.design.team_colors;
            changed();
          } }), "A club's own colour on team pieces, in every uniform; add CC for City Connect only."),
        field("SIZE", h("input", { type: "text", value: st.design.size.join(" x "), onchange: (ev) => {
          const m = ev.target.value.match(/(\d+)\D+(\d+)/);
          if (m) { st.design.size = [Math.max(1, Math.min(1920, +m[1])), Math.max(1, Math.min(1080, +m[2]))]; changed(); }
        } }), "The design's width and height in screen pixels."),
        field("NAME", h("input", { type: "text", value: st.design.name, onchange: (ev) => {
          const v = ev.target.value.replace(/[^A-Za-z0-9_ .-]/g, "").slice(0, 48);
          if (v) { st.design.name = v; changed(); renderTop(); }
        } }))),
      st.design.replaces ? null : h("label", { class: "sb-check" }, h("input", { type: "checkbox", checked: !!st.design.bars,
        onchange: (ev) => { if (ev.target.checked) st.design.bars = true; else delete st.design.bars; changed(); } }),
      "Keep the game's batter and pitcher bars")];
  }

  function designSide() {
    if (!st.design) return [];
    return [layersBox(), chosenPiece(), ruleBox(), designColours()];
  }

  // the design's entrance, played in the sandbox the way the game runs it (60 frames a second)
  function entranceAt(n, out) {
    const path = st.scene && st.scene.design_pieces ? st.scene.design_pieces[n.key] : null;
    const p = path ? pieceAt(path) : null;
    if (!p || !p.enter) return;
    const e = p.enter, delay = e.delay || 0, frames = e.frames || 20, f = st.entrance;
    const t = Math.max(0, Math.min(1, (f - delay) / frames));
    const [dx, dy] = e.from || [0, 0];
    out.x = n.x + dx * (1 - t);
    out.y = n.y + dy * (1 - t);
    if (e.fade !== false) out.a = n.colour[3] * t;
  }
  function renderEntrance() {
    let longest = 0;
    if (st.design) walkDesign(st.design.pieces, [], (p) => { if (p.enter) longest = Math.max(longest, (p.enter.delay || 0) + (p.enter.frames || 20)); });
    put(animRow, h("span", { class: "sb-row-h" }, "ANIMATION"),
      longest ? btn("PLAY DESIGN: ENTRANCE", "ghost", () => {
        let start = null;
        const tick = (now) => {
          if (start === null) start = now;
          st.entrance = (now - start) * 60 / 1000;
          paint();
          if (st.entrance < longest) requestAnimationFrame(tick); else { st.entrance = null; paint(); }
        };
        requestAnimationFrame(tick);
      }, "Plays how the pieces arrive when the scorebug first shows.") : h("span", { class: "field-hint" }, "No piece of this design has a motion yet."));
  }

  // ---- the graph view: data on the left, rules in the middle, pieces on the right ---------------------------------
  function renderGraph() {
    graphBox.hidden = !st.graph || st.mode !== "design";
    canvas.hidden = !graphBox.hidden;
    if (graphBox.hidden) { paint(); return; }
    const pieces = [];
    walkDesign(st.design.pieces, [], (p, path) => pieces.push({ p, path }));
    const data = new Map([["Away team", { side: "away" }], ["Home team", { side: "home" }]]);
    const rules = [];
    const addData = (q) => { if (!data.has(q)) data.set(q, { query: q }); };
    for (const { p, path } of pieces) {
      (p.data || []).forEach(addData);
      if (p.switch) addData(p.switch);
      if (p.when) {
        const list = p.when.all || p.when.any || [p.when];
        list.forEach((r) => addData(r.data));
        rules.push({ p, path, list, how: p.when.any ? "or" : "and" });
      }
    }
    for (const q of st.graphExtra || []) addData(q);
    const rowH = 34, w = 1100;
    const height = Math.max(data.size, rules.length, pieces.length) * rowH + 40;
    const ns = "http://www.w3.org/2000/svg";
    const svg = document.createElementNS(ns, "svg");
    svg.setAttribute("viewBox", `0 0 ${w} ${height}`);
    svg.setAttribute("class", "sb-graph-svg");
    const el = (tag, attrs, text) => {
      const e = document.createElementNS(ns, tag);
      for (const [k, v] of Object.entries(attrs)) e.setAttribute(k, v);
      if (text) e.textContent = text;
      svg.append(e);
      return e;
    };
    const dataAt = new Map(), pieceY = new Map(), ruleY = new Map();
    [...data.keys()].forEach((q, i) => dataAt.set(q, 30 + i * rowH));
    rules.forEach((r, i) => ruleY.set(r.path.join(","), 30 + i * rowH));
    pieces.forEach((x, i) => pieceY.set(x.path.join(","), 30 + i * rowH));
    const wire = (x1, y1, x2, y2, cls) => el("path", { d: `M${x1},${y1} C${(x1 + x2) / 2},${y1} ${(x1 + x2) / 2},${y2} ${x2},${y2}`, class: "sb-wire " + (cls || "") });
    for (const { p, path } of pieces) {
      const py = pieceY.get(path.join(","));
      for (const q of p.data || []) wire(300, dataAt.get(q), 760, py, "show");
      if (p.switch) wire(300, dataAt.get(p.switch), 760, py, "show");
      const side = p.team || p.tint || p.logo;
      if (side === "away" || side === "home") wire(300, dataAt.get(side === "away" ? "Away team" : "Home team"), 760, py, "team");
    }
    for (const r of rules) {
      const ry = ruleY.get(r.path.join(","));
      for (const x of r.list) wire(300, dataAt.get(x.data), 420, ry);
      wire(640, ry, 760, pieceY.get(r.path.join(",")));
    }
    const box = (x, y, bw, label, cls, extra) => {
      const g = document.createElementNS(ns, "g");
      g.setAttribute("class", "sb-node " + cls);
      g.setAttribute("transform", `translate(${x},${y - 13})`);
      const rect = document.createElementNS(ns, "rect");
      rect.setAttribute("width", bw); rect.setAttribute("height", 26);
      const t = document.createElementNS(ns, "text");
      t.setAttribute("x", 8); t.setAttribute("y", 17);
      t.textContent = label.length > 44 ? label.slice(0, 43) + "…" : label;
      const title = document.createElementNS(ns, "title");
      title.textContent = label;
      g.append(rect, t, title);
      Object.assign(g, extra || {});
      svg.append(g);
      return g;
    };
    for (const [q, d] of data) {
      const g = box(10, dataAt.get(q), 290, q, "data");
      g.addEventListener("pointerdown", (ev) => startWire(ev, q, d));
    }
    for (const r of rules) {
      const g = box(420, ruleY.get(r.path.join(",")), 220, r.list.map((x) => `${x.data.split(" ").pop()} ${x.is} ${x.value}`).join(` ${r.how} `), "rule");
      g.addEventListener("click", () => { st.dsel = r.path; renderSide(); renderGraph(); });
    }
    for (const { p, path } of pieces) {
      const k = kindOf(p);
      const label = `${"  ".repeat(Math.floor(path.length / 2))}${p.name || (k === "text" ? `“${p.text}”` : k)}`;
      const g = box(760, pieceY.get(path.join(",")), 320, label, "piece" + (st.dsel && st.dsel.join(",") === path.join(",") ? " on" : ""));
      g.dataset.path = path.join(",");
      g.addEventListener("click", () => { st.dsel = path; renderSide(); renderGraph(); });
    }
    const add = h("select", { "aria-label": "Add a data box", onchange: (ev) => {
      if (ev.target.value) { st.graphExtra = (st.graphExtra || []).concat(ev.target.value); renderGraph(); }
    } }, h("option", { value: "" }, "Add a data box…"), (st.starters ? st.starters.data : []).map((d) => h("option", { value: d.query }, d.name)));
    put(graphBox, h("div", { class: "sb-row" }, add, h("span", { class: "field-hint" }, "Drag a data box onto a piece: text shows it, anything else is drawn only while it is 1. Drag a team onto a team colour, tint or logo to switch its side.")), svg);

    function startWire(ev, q, d) {
      ev.preventDefault();
      const pt = svg.createSVGPoint();
      const toSvg = (e) => { pt.x = e.clientX; pt.y = e.clientY; return pt.matrixTransform(svg.getScreenCTM().inverse()); };
      const from = toSvg(ev);
      const line = el("line", { x1: 300, y1: dataAt.get(q), x2: from.x, y2: from.y, class: "sb-wire drag" });
      const move = (e) => { const p = toSvg(e); line.setAttribute("x2", p.x); line.setAttribute("y2", p.y); };
      const up = (e) => {
        window.removeEventListener("pointermove", move);
        window.removeEventListener("pointerup", up);
        line.remove();
        const target = document.elementFromPoint(e.clientX, e.clientY);
        const g = target && target.closest ? target.closest(".sb-node.piece") : null;
        if (!g) return;
        const path = g.dataset.path.split(",").map(Number);
        const p = pieceAt(path);
        const k = kindOf(p);
        if (d.side) {
          if (k === "team" || k === "tint" || k === "logo") { p[k] = d.side; changed(); }
          return;
        }
        if (k === "text") {
          p.data = (p.data || []).concat(q);
          p.text = (p.text === "TEXT" ? "" : p.text + " ") + `^d${p.data.length - 1}^`;
        } else {
          const rule = { data: q, is: "==", value: 1 };
          if (!p.when) p.when = rule;
          else p.when = { all: (p.when.all || [p.when]).concat(rule) };
        }
        st.dsel = path;
        changed();
      };
      window.addEventListener("pointermove", move);
      window.addEventListener("pointerup", up);
    }
  }

  // ---- stadium boards and broadcast packs: colours, match a scorebug --------------------------------------------
  function boardsBox() {
    if (!isBoard() && !isCards()) return [];
    const park = isBoard() ? st.theme.slice(6).split("/")[0] : null;
    if (park && !st.boardColours) {
      st.boardColours = [];
      post("boards/colours", { park }).then((r) => { if (r.ok) { st.boardColours = r.data.colours; renderSide(); } });
    }
    const source = h("select", { "aria-label": "Scorebug to match" },
      st.themes.filter((t) => t.ok).map((t) => h("option", { value: t.id }, t.label + "'s scorebug")));
    const keep = h("input", { type: "checkbox", checked: st.matchKeep, onchange: (ev) => { st.matchKeep = ev.target.checked; } });
    const font = h("input", { type: "checkbox", checked: st.matchFont, onchange: (ev) => { st.matchFont = ev.target.checked; } });
    const done = (r) => {
      if (!r.ok) { toast(r.data.error, true); return; }
      toast(`Saved in ${r.data.mod}; it goes into the game at your next Play.`);
      st.boardColours = null;
      loadTheme();
    };
    const match = (which) => post(park ? "boards/match" : "broadcast/match", park
      ? { park: which, source: { theme: source.value }, keep: keep.checked, font: font.checked }
      : { pack: st.theme, source: { theme: source.value }, font: font.checked }).then(done);
    return [h("h3", { class: "cr-h" }, park ? `${park} BOARDS` : "BROADCAST SCREENS"),
      park ? [h("p", { class: "field-hint" }, "The colours this park's boards use most. Click one to change it on every board of the park."),
        h("div", { class: "sb-chips" }, (st.boardColours || []).map((c) => h("label", { class: "sb-chip", title: `${c.colour}: ${c.count} pieces`, style: { background: c.colour } },
          h("input", { type: "color", value: c.colour, class: "sb-chip-in", "aria-label": `Change ${c.colour}`,
            onchange: (ev) => post("boards/recolour", { park, from: c.colour, to: ev.target.value }).then(done) }))))] : null,
      h("div", { class: "sb-props" }, field("MATCH", source)),
      park ? h("label", { class: "sb-check" }, keep, "Keep the park's colour") : null,
      h("label", { class: "sb-check" }, font, "Use its font"),
      h("div", { class: "cr-actions" },
        btn("MATCH A SCOREBUG", "mint", () => match(park), park ? "Repaints this park's boards in the scorebug's colours." : "Repaints these broadcast screens in the scorebug's colours."),
        park ? btn("MATCH EVERY PARK…", "ghost", async () => {
          if (await confirmDialog("Repaints the boards of every club's ballpark in the scorebug's colours.", "MATCH EVERY PARK")) match("all");
        }) : null,
        park ? btn("BACK TO THE PARK'S COLOURS", "ghost", () => post("boards/clear", { park }).then(done), "Takes this park's board colours out of your mod.") : null)];
  }

  // ---- saving -----------------------------------------------------------------------------------------------------
  async function save() {
    tidy();
    const r = await post("save", { theme: st.theme, asset: st.asset, state: st.edits });
    if (!r.ok) { toast(r.data.error, true); return; }
    toast(r.data.saved ? `Saved in ${r.data.mod}; it goes into the game at your next Play.` : `Took this overlay's changes out of ${r.data.mod}.`);
    if (r.data.warning) noticeDialog("SAVED", [r.data.warning]);
    loadTheme();
  }

  function saveStyle() {
    tidy();
    dialog("SAVE AS STYLE", [h("p", { class: "modal-text" }, "Makes a mod called “Scorebug: <name>” holding this look, to switch on or share from MODS."),
      dialogField("sb-style-name", "Name", "")],
    [{ label: "SAVE", kind: "mint", submit: true }, { label: "CANCEL", onclick: (close) => close() }],
    async () => {
      const name = $("sb-style-name").value;
      const r = await post("style", { theme: st.theme, asset: st.asset, state: st.edits, name });
      if (!r.ok) { toast(r.data.error, true); return; }
      modalClose();
      toast(`Made the mod ${r.data.mod}${r.data.mod_on ? "; it is on" : ""}.`);
    });
  }

  async function resetAll() {
    if (!await confirmDialog("Takes every change on this overlay away in the sandbox; SAVE TO MY MOD then takes it out of your mod too.", "BACK TO THE GAME'S LOOK")) return;
    st.edits = blank();
    st.sel = null;
    redraw();
  }

  let started = false;
  function onRoute() {
    if (location.hash.replace("#", "") !== "scoreboards") { if (st.anim.playing) stopPlay(); return; }
    if (!started) { started = true; start(); }
  }
  window.addEventListener("hashchange", onRoute);
  if (location.hash.replace("#", "") === "scoreboards") route();
  onRoute();
})();
