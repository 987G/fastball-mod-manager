"use strict";
/* 3D STADIUMS screen: a park's scene drawn in 3D with its textures (view3d.js), ORBIT or FLY THROUGH (W A S D, Q / E
 * down and up, drag to look, Shift to hurry, the wheel sets the speed), HIDE ROOF, SAVE IMAGE; click a surface to pick
 * it, then SHOW IN TEXTURES (the TEXTURES screen opens on its texture) or REPLACE WITH PNG (the TEXTURES screen's own
 * route; a format the manager can't write is refused with its sentence). Loaded after app.js, create.js and
 * view3d.js (defer); adds its own pill and screen. Requests go to /api/create/stadiums/ (app/scenesapi.py); pictures
 * through /api/create/tex/ (kind "scene"). */
(() => {
  const C = "/api/create/";
  const get = (path, query) => api(C + path + (query ? "?" + new URLSearchParams(query) : ""));
  const post = (path, body) => api(C + path, body);
  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
  const put = (el, ...kids) => el.replaceChildren(...kids.flat(Infinity).filter((k) => k !== null && k !== undefined && k !== false));
  const btn = (label, cls, onclick, title) => h("button", { class: "btn small " + (cls || "ghost"), type: "button", onclick, title: title || null }, label);
  const shared = () => window.createShared;
  const SEE_THROUGH = /dither|alpha|net|glass|chain|rail/i;

  const builds = document.querySelector('#nav [data-screen="builds"]');
  builds.before(h("a", { class: "pill", href: "#stadiums", "data-screen": "stadiums" }, "3D STADIUMS"));
  SCREENS.push("stadiums");
  const screen = h("section", { class: "screen create", id: "screen-stadiums", hidden: true });
  $("main").append(screen);

  const st = { parks: [], park: null, info: null, roofHidden: false, seq: 0, picked: -1, fly: false };
  const list = h("div", { class: "cr-list", role: "list" });
  const side = h("aside", { class: "cr-side" });
  const canvas = h("canvas", { class: "mdl-canvas", "aria-label": "The picked park, drawn in 3D" });
  const note = h("p", { class: "mdl-note", "aria-live": "polite" }, "Pick a park on the left.");
  const bar = h("div", { class: "mdl-bar" });
  const keysHint = h("p", { class: "std-keys", hidden: true }, "W A S D move, Q and E go down and up, drag to look around, hold Shift to go faster.");
  screen.append(h("div", { class: "cr-layout three mdl-layout" },
    h("section", { class: "panel cr-panel" },
      h("div", { class: "panel-head" }, h("h2", { class: "panel-h" }, "3D STADIUMS"), h("span", { class: "panel-count", id: "std-count" })),
      h("p", { class: "lib-hint" }, "Pick a park to walk around it in 3D; click a sign or wall to change its texture."),
      list),
    h("section", { class: "panel mdl-view" }, bar, h("div", { class: "mdl-stage" }, canvas, keysHint, note)),
    side));

  let view = null;
  function viewer() {
    if (view) return view;
    try {
      view = View3D.create(canvas, { onPick: (i) => pickPart(i), clear: [0.42, 0.55, 0.70],
        onLost: () => { note.hidden = false; note.textContent = "The 3D view ran out of graphics memory; press F5 and pick the park again."; } });
    } catch (e) { view = null; }
    if (!view) note.textContent = "This window can't draw 3D (WebGL is off), so parks can't be shown here.";
    return view;
  }

  async function loadParks() {
    put(list, h("p", { class: "panel-note cr-pad" }, "Reading the game's file list …"));
    const r = await get("stadiums/parks");
    if (!r.ok) { put(list, h("div", { class: "state-error" }, r.data.error)); return; }
    st.parks = r.data.parks;
    $("std-count").textContent = `${st.parks.length} PARKS`;
    put(list, st.parks.length ? st.parks.map((p) => h("button", { class: "cr-row mdl-row", type: "button", "data-park": p.id,
      onclick: () => openPark(p.id) }, h("span", { class: "cr-row-name" }, p.label)))
      : h("p", { class: "field-hint cr-pad" }, "The game has no parks with a scene."));
  }

  async function openPark(id) {
    const seq = ++st.seq;
    st.park = id; st.info = null; st.picked = -1;
    for (const r of list.querySelectorAll(".mdl-row")) r.classList.toggle("on", r.dataset.park === id);
    renderSide(); renderBar();
    const v = viewer();
    if (!v) return;
    note.hidden = false;
    note.textContent = "Reading the park …";
    const info = await get("stadiums/info", { park: id });
    if (seq !== st.seq) return;
    if (!info.ok) { note.textContent = info.data.error; return; }
    st.info = info.data;
    renderBar(); renderSide();
    let b = await post("stadiums/build", { park: id });
    while (b.ok && !b.data.ready && b.data.running) {
      note.textContent = `Reading the park … ${b.data.total ? Math.round(100 * b.data.done / b.data.total) : 0}%`;
      await sleep(300);
      if (seq !== st.seq) return;
      b = await get("stadiums/job", { id: b.data.job });
    }
    if (!b.ok || b.data.error) { note.textContent = b.ok ? b.data.error : b.data.error; return; }
    const resp = await fetch(C + "stadiums/blob?" + new URLSearchParams({ park: id }));
    if (seq !== st.seq) return;
    if (!resp.ok) { note.textContent = "The park could not be read."; return; }
    const parts = st.info.parts;
    const head = v.load(await resp.arrayBuffer(), (m) => {
      const p = parts[m.index];
      return { texture: p.texture, part: p, alphaCut: SEE_THROUGH.test(p.name) ? 0.45 : 0 };
    });
    // start behind home plate, looking at the field and stands (the far background cards are left out of the frame)
    const lo = [Infinity, Infinity, Infinity], hi = [-Infinity, -Infinity, -Infinity];
    for (const p of v.parts) {
      const mid = [(p.lo[0] + p.hi[0]) / 2, (p.lo[2] + p.hi[2]) / 2];
      if (Math.hypot(p.hi[0] - p.lo[0], p.hi[2] - p.lo[2]) > 1200 || Math.hypot(...mid) > 600) continue;
      for (let k = 0; k < 3; k++) { lo[k] = Math.min(lo[k], p.lo[k]); hi[k] = Math.max(hi[k], p.hi[k]); }
    }
    if (lo[0] === Infinity) { lo.splice(0, 3, ...head.bounds.slice(0, 3)); hi.splice(0, 3, ...head.bounds.slice(3)); }
    v.frame(lo, hi, { yaw: 0, pitch: 0.45, dist: 1.5, centre: [(lo[0] + hi[0]) / 2, 0, (lo[2] + hi[2]) / 2] });
    applyHidden();
    const cant = head.cant || 0, capped = head.capped || 0;
    note.textContent = [cant ? `${cant} ${cant === 1 ? "part" : "parts"} of this park can't be drawn here.` : "",
      capped ? `${capped} ${capped === 1 ? "part was" : "parts were"} left out to keep the view fast.` : ""].filter(Boolean).join(" ");
    note.hidden = !cant && !capped;
    if (st.fly) v.setMode("fly");
    loadTextures(seq);
  }

  async function loadTextures(seq) {
    const r = await post("stadiums/textures", { park: st.park });
    if (!r.ok || seq !== st.seq) return;
    const byWhere = new Map();
    for (const [name, w] of Object.entries(st.info.textures)) if (w) {
      const k = `${w.pack}#${w.index}`;
      if (!byWhere.has(k)) byWhere.set(k, []);
      byWhere.get(k).push(name);
    }
    await Promise.all(r.data.runs.map(async (run) => {
      const done = new Set();
      let job = run;
      for (;;) {
        for (const i of job.ready) {
          if (done.has(i)) continue;
          done.add(i);
          const names = byWhere.get(`${run.pack}#${i}`) || [];
          const ours = names.filter((n) => st.info.textures[n].mine), game = names.filter((n) => !st.info.textures[n].mine);
          if (game.length) picture(run.pack, i, game, seq);
          for (const n of ours) picture(run.pack, i, [n], seq, true);   // what the game will show: the mod's picture
        }
        if (!job.running || seq !== st.seq) break;
        await sleep(500);
        const s = await get("tex/job", { id: job.job });
        if (!s.ok) break;
        job = s.data;
      }
    }));
  }

  async function picture(pack, index, names, seq, mine) {
    const img = new Image();
    img.src = mine ? C + "stadiums/mine?" + new URLSearchParams({ pack, name: names[0], t: Date.now() })
      : C + "tex/picture?" + new URLSearchParams({ path: pack, i: index, kind: "scene" });
    // a mod's picture: stadiums/mine (the switched-on mods' and your own, as the game will have them)
    try { await img.decode(); } catch (e) { return; }
    if (seq !== st.seq) return;
    for (const n of names) view.texture(n, img);
  }

  function applyHidden() {
    if (view) view.hide((p) => st.roofHidden && p.part && p.part.roof);
  }

  function renderBar() {
    const f = st.info;
    put(bar,
      h("div", { class: "mdl-looks", role: "group", "aria-label": "Camera" },
        h("button", { class: "pill small" + (st.fly ? "" : " active"), type: "button", title: "Drag to turn round the park, the wheel zooms.",
          onclick: () => { st.fly = false; keysHint.hidden = true; if (view) view.setMode("orbit"); renderBar(); } }, "ORBIT"),
        h("button", { class: "pill small" + (st.fly ? " active" : ""), type: "button", title: "Walk around the park with W A S D; Q and E go down and up.",
          onclick: () => { st.fly = true; keysHint.hidden = false; if (view) { view.setMode("fly"); canvas.focus(); } renderBar(); } }, "FLY THROUGH")),
      f && f.roof ? h("button", { class: "pill small" + (st.roofHidden ? " active" : ""), type: "button", title: "Takes the roof away so you can see into the park.",
        onclick: () => { st.roofHidden = !st.roofHidden; applyHidden(); renderBar(); } }, "HIDE ROOF") : null,
      h("span", { class: "mdl-spacer" }),
      btn("RESET VIEW", "ghost", () => { if (view) { view.reset(); if (st.fly) { view.mode = "orbit"; view.setMode("fly"); } } }, "Puts the view back to the start."),
      btn("SAVE IMAGE", "mint", () => { if (view && view.parts.length) view.save(st.park || "stadium"); }, "Saves what the view shows as a PNG in your Downloads folder."));
  }

  function pickPart(i) {
    st.picked = i;
    if (view) { view.selected = i; view.redraw(); }
    renderSide();
  }

  function renderSide() {
    const f = st.info;
    if (!f) { put(side, h("p", { class: "panel-note" }, "Pick a park on the left.")); return; }
    const p = st.picked >= 0 && view ? view.parts[st.picked] : null;
    if (!p) {
      put(side, h("h3", { class: "card-title cr-title" }, st.park),
        h("p", { class: "panel-path" }, f.path),
        h("p", { class: "field-hint" }, "Click a sign, a wall or the grass to see which texture it uses."),
        shared() ? shared().savingLine(f.saving, () => openPark(st.park)) : null);
      return;
    }
    const part = p.part;
    const where = part.texture ? f.textures[part.texture] : null;
    put(side,
      h("h3", { class: "card-title cr-title" }, part.texture || part.name),
      h("p", { class: "panel-path" }, part.name),
      !part.texture ? h("p", { class: "field-hint" }, "This part has no colour texture of its own.")
        : !where ? h("p", { class: "field-hint" }, "Its texture is not in this park's packs, so it can't be opened from here.")
          : [h("p", { class: "panel-path" }, `${where.pack} · #${where.index}`),
            where.mine ? h("p", { class: "cr-badge" }, "A MOD REPLACES THIS TEXTURE") : null,
            h("div", { class: "cr-actions" },
              btn("SHOW IN TEXTURES", "ghost", () => window.openTexturesPack && window.openTexturesPack(where.pack, where.index), "Opens this texture on the TEXTURES screen."),
              where.writable ? btn("REPLACE WITH PNG", "mint", () => replace(part.index), "Puts a picture you pick into your mod in place of this texture.") : null),
            where.writable ? null : h("p", { class: "field-hint" }, "This texture is in a format the manager can't write yet, so it can't be replaced; EXPORT on the TEXTURES screen still saves it."),
            where.writable && part.emissive ? h("p", { class: "field-hint" }, "This sign glows at night: your picture replaces its glow too, so the new sign lights up instead of the old one.") : null,
            shineLine(part, f),
            where.writable && !where.own ? h("p", { class: "field-hint" }, "This texture is shared by other parks, so a new picture changes it in those parks too.") : null],
      lightLine(part.light),
      btn("CLEAR", "ghost", () => pickPart(-1), "Unpicks the part."),
      shared() ? shared().savingLine(f.saving, () => openPark(st.park)) : null);
  }

  function shineLine(part, f) {   // the old lettering is in the shine texture too
    const where = part.shine ? f.textures[part.shine] : null;
    if (!where) return null;
    return [h("p", { class: "field-hint" }, `Its shine is in ${part.shine}. If the old lettering still shows faintly on your new sign, fill that texture with the colour around the old letters.`),
      h("div", { class: "cr-actions" },
        btn("SHOW SHINE", "ghost", () => window.openTexturesPack && window.openTexturesPack(where.pack, where.index), "Opens the shine texture on the TEXTURES screen."))];
  }

  function lightLine(light) {     // where the park's baked light for this part is
    if (!light) return null;
    const [x0, y0, x1, y1] = light.box;
    return [h("p", { class: "field-hint" }, `Its baked light is in ${light.texture}, from ${x0} to ${x1} across and ${y0} to ${y1} down.`),
      h("div", { class: "cr-actions" },
        btn("SHOW LIGHT", "ghost", () => window.openTexturesPack && window.openTexturesPack(light.pack, light.index), "Opens the park's baked light on the TEXTURES screen."))];
  }

  async function replace(index) {
    const sh = shared();
    const file = await sh.pickFile("image/png,image/jpeg,image/webp");
    if (!file) return;
    try {
      const up = await sh.upload(file, true);
      const r = await post("stadiums/replace", { park: st.park, part: index, upload: up });
      if (!r.ok) throw new Error(r.data.error);
      sh.wrote(r.data, r.data.name);
      if (r.data.glow === "cant") toast("Its night glow is in a format the manager can't write yet, so the old sign may still show after dark.", true);
      const name = r.data.name, where = st.info.textures[name];
      where.mine = true;
      renderSide();
      picture(where.pack, where.index, Object.keys(st.info.textures).filter((n) => {
        const w = st.info.textures[n];
        return w && w.pack === where.pack && w.index === where.index;
      }), st.seq, true);
    } catch (e) { toast(e.message, true); }
  }

  let started = false;
  function onRoute() {
    if (location.hash.replace("#", "") !== "stadiums") return;
    if (!started) { started = true; loadParks(); renderSide(); renderBar(); }
    if (view) view.redraw();
  }
  window.addEventListener("hashchange", onRoute);
  if (location.hash.replace("#", "") === "stadiums") route();
  onRoute();
})();
