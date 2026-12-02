"use strict";
/* ON A PLAYER (TEXTURES > Uniforms > ON A PLAYER): the game's body, jersey, pants and cap models (app/player3d.py)
 * wearing the picked uniform's textures, with a name and number made from a uniform's own lettering (its letters and
 * numbers glyph strips) or another team's; FRONT / BACK / HELMET views and SAVE IMAGE. The head and the helmet are our
 * own simple shapes (the game builds heads at run time and has no helmet model that takes a uniform's texture).
 * Loaded before create.js (defer), which adds the tool when window.PlayerView exists; uses view3d.js and app.js's
 * helpers. Requests: /api/create/player/... (app/scenesapi.py), pictures through /api/create/tex/ (kind "scene"). */
window.PlayerView = (() => {
  const C = "/api/create/";
  const get = (path, query) => api(C + path + (query ? "?" + new URLSearchParams(query) : ""));
  const post = (path, body) => api(C + path, body);
  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
  const btn = (label, cls, onclick, title) => h("button", { class: "btn small " + (cls || "ghost"), type: "button", onclick, title: title || null }, label);
  const SKIN = [0.80, 0.62, 0.50];
  // the jersey's UV_playerNumber on the back: u 0 to 0.125 (1/8 of the game's numbers strip, two digits) across the
  // back from the player's left to right, v 2 to 3 from the top of the number to its bottom (read off the model)
  const NUMBER_AREA = [0, 2, 0.125, 3];
  const HEAD = { at: [0, 2.52, 0.02], r: 0.34 };
  const st = { geo: null, view: null, canvas: null, slot: null, letters: null, name: "PLAYER", number: "26", seq: 0,
    lettering: {}, helmet: [0.2, 0.2, 0.25], shot: "front", lettersTeam: "" };

  const folderOf = (slot) => (slot && slot.packs.length ? slot.packs[0].path.split("/").slice(0, -1).join("/") : null);

  // ---- lettering: glyphs cut from a strip at its see-through columns ---------------------------------------------
  function glyphs(img) {
    const c = document.createElement("canvas");
    c.width = img.naturalWidth; c.height = img.naturalHeight;
    const g = c.getContext("2d");
    g.drawImage(img, 0, 0);
    const d = g.getImageData(0, 0, c.width, c.height).data;
    const cols = [];
    for (let x = 0; x < c.width; x++) {
      let ink = false;
      for (let y = 0; y < c.height && !ink; y++) ink = d[(y * c.width + x) * 4 + 3] > 24;
      cols.push(ink);
    }
    const out = [];
    for (let x = 0; x < cols.length;) {
      if (!cols[x]) { x++; continue; }
      const s = x;
      while (x < cols.length && cols[x]) x++;
      if (x - s > 2) out.push({ x: s, w: x - s });
    }
    return { canvas: c, cells: out };
  }

  function word(strip, text, chars, w, h) {
    const c = document.createElement("canvas");
    c.width = w; c.height = h;
    if (!strip) return c;
    const g = c.getContext("2d");
    const known = strip.cells.filter(Boolean);
    const space = known.length ? known.reduce((a, p) => a + p.w, 0) / known.length : strip.canvas.height * 0.5;
    // a space is a gap as wide as an average letter; a character the strip lacks is left out
    const picks = [...text].map((ch) => (ch === " " ? { space: true, w: space } : strip.cells[chars.indexOf(ch)])).filter(Boolean);
    while (picks.length && picks[0].space) picks.shift();
    while (picks.length && picks[picks.length - 1].space) picks.pop();
    if (!picks.length) return c;
    const gap = strip.canvas.height * 0.08;
    const total = picks.reduce((a, p) => a + p.w, 0) + gap * (picks.length - 1);
    const k = Math.min(h / strip.canvas.height, (w * 0.92) / total);
    let x = (w - total * k) / 2;
    for (const p of picks) {
      if (!p.space) g.drawImage(strip.canvas, p.x, 0, p.w, strip.canvas.height, x, (h - strip.canvas.height * k) / 2, p.w * k, strip.canvas.height * k);
      x += (p.w + gap) * k;
    }
    return c;
  }

  function refreshLettering() {
    const v = st.view;
    if (!v) return;
    const L = st.lettering;
    v.texture("name", word(L.letters, st.name.toUpperCase(), "ABCDEFGHIJKLMNOPQRSTUVWXYZ'-.", 1024, 128), "clamp");
    v.texture("number", word(L.numbers, st.number, "0123456789", 512, 384), "clamp");
  }

  // ---- a sphere of our own (head, helmet) ----------------------------------------------------------------------
  function sphere(at, r, top) {
    const pos = [], nrm = [], uvs = [], idx = [];
    const rings = 18, segs = 28;
    for (let i = 0; i <= rings; i++) {
      const t = (i / rings) * (top ? Math.PI * 0.55 : Math.PI);
      for (let j = 0; j <= segs; j++) {
        const p = (j / segs) * Math.PI * 2;
        const n = [Math.sin(t) * Math.sin(p), Math.cos(t), Math.sin(t) * Math.cos(p)];
        nrm.push(...n);
        pos.push(at[0] + r * n[0], at[1] + r * n[1] * (top ? 1 : 1.12), at[2] + r * n[2]);
        uvs.push(j / segs, i / rings);
      }
    }
    for (let i = 0; i < rings; i++) for (let j = 0; j < segs; j++) {
      const a = i * (segs + 1) + j, b = a + segs + 1;
      idx.push(a, b, a + 1, a + 1, b, b + 1);
    }
    return { positions: new Float32Array(pos), normals: new Float32Array(nrm), uvs: new Float32Array(uvs), indices: new Uint16Array(idx) };
  }

  // ---- the screen ------------------------------------------------------------------------------------------------
  async function render(main, ctx) {
    const seq = ++st.seq;
    const slotFolder = folderOf(ctx.slot);
    if (!slotFolder) { main.replaceChildren(h("p", { class: "panel-note cr-pad" }, "Pick a uniform on the left first.")); return; }
    st.slot = slotFolder;
    if (!st.letters || !st.lettersTeam) st.letters = slotFolder;
    const canvas = st.canvas || (st.canvas = h("canvas", { class: "mdl-canvas", "aria-label": "The uniform on a player, in 3D" }));
    const note = h("p", { class: "mdl-note", "aria-live": "polite" }, "Dressing the player …");
    const nameIn = h("input", { class: "code-search ply-in", value: st.name, maxlength: "14", spellcheck: "false", "aria-label": "Name on the back",
      oninput: () => { st.name = nameIn.value.replace(/[^A-Za-z'.\- ]/g, ""); refreshLettering(); } });
    const numIn = h("input", { class: "code-search ply-in ply-num", value: st.number, maxlength: "2", inputmode: "numeric", "aria-label": "Number",
      oninput: () => { st.number = numIn.value.replace(/\D/g, ""); refreshLettering(); } });
    const teams = [];
    for (const g of ctx.catalog.groups) for (const t of g.teams) teams.push({ key: `${g.name}/${t.name}`, label: `${t.label} (${g.label})`, team: t });
    const teamSel = h("select", { "aria-label": "Lettering from", onchange: () => {
      st.lettersTeam = teamSel.value;
      const t = teams.find((x) => x.key === teamSel.value);
      const slot = t ? (t.team.slots.find((s) => s.name === "HOME") || t.team.slots[0]) : null;
      st.letters = t ? folderOf(slot) : slotFolder;
      render(main, ctx);
    } }, h("option", { value: "" }, "This uniform's own"), teams.map((t) => h("option", { value: t.key, selected: t.key === st.lettersTeam }, t.label)));
    const look = (id, label, title) => h("button", { class: "pill small" + (st.shot === id ? " active" : ""), type: "button", title,
      onclick: (ev) => { st.shot = id; for (const b of ev.target.parentNode.children) b.classList.toggle("active", b === ev.target); aim(); } }, label);
    main.replaceChildren(
      h("div", { class: "panel-head" }, h("h2", { class: "panel-h" }, "ON A PLAYER"), h("span", { class: "panel-count" }, `${ctx.team.label} · ${ctx.slot.label}`)),
      h("p", { class: "lib-hint" }, "The uniform on the game's own player models, with a name and number of your choice."),
      h("div", { class: "ply-fields" },
        h("label", { class: "field" }, h("span", {}, "Name"), nameIn),
        h("label", { class: "field" }, h("span", {}, "Number"), numIn),
        h("label", { class: "field" }, h("span", {}, "Lettering from"), teamSel)),
      h("div", { class: "mdl-bar" },
        h("div", { class: "mdl-looks", role: "group", "aria-label": "View" },
          look("front", "FRONT", "Looks at the front of the player."), look("back", "BACK", "Looks at the name and number on the back."),
          look("helmet", "HELMET", "Shows the player in the uniform's batting helmet.")),
        h("span", { class: "mdl-spacer" }),
        btn("SAVE IMAGE", "mint", () => st.view && st.view.save(`${ctx.team.name}_${ctx.slot.name}`), "Saves what the view shows as a PNG in your Downloads folder.")),
      h("div", { class: "mdl-stage ply-stage" }, canvas, note));
    if (!st.view) {
      try {
        st.view = View3D.create(canvas, { clear: [0.10, 0.13, 0.18],
          onLost: () => { note.hidden = false; note.textContent = "The 3D view ran out of graphics memory; press F5 and open ON A PLAYER again."; } });
      } catch (e) { st.view = null; }
      if (!st.view) { note.textContent = "This window can't draw 3D (WebGL is off), so the player can't be shown here."; return; }
    }
    const v = st.view;
    if (!st.geo) {
      const resp = await fetch(C + "player/geometry");
      if (!resp.ok) { const d = await resp.json().catch(() => ({})); note.textContent = d.error || "The player models could not be read."; return; }
      st.geo = await resp.arrayBuffer();
    }
    if (seq !== st.seq) return;
    v.load(st.geo, (m) => ({ role: m.role, texture: m.role === "skin" ? null : m.role, tint: m.role === "skin" ? SKIN : null,
      layers: m.role === "jersey-color" ? [{ uv: 2, texture: "name", rect: [0, 0, 1, 1] }, { uv: 3, texture: "number", rect: NUMBER_AREA }] : [] }));
    const head = sphere(HEAD.at, HEAD.r, false);
    v.add(Object.assign(head, { role: "head", tint: SKIN }));
    const helmet = sphere([HEAD.at[0], HEAD.at[1] + 0.05, HEAD.at[2] - 0.02], HEAD.r * 1.16, true);
    v.add(Object.assign(helmet, { role: "helmet", tint: st.helmet }));
    v.frame([-1.2, -3.2, -0.7], [1.2, 3.0, 0.7], { yaw: 0, pitch: 0.08, dist: 2.3, centre: [0, -0.1, 0] });
    aim();
    note.hidden = false;
    note.textContent = "Drawing the uniform's textures …";
    const u = await get("player/uniform", { slot: slotFolder, letters: st.letters });
    if (seq !== st.seq) return;
    if (!u.ok) { note.textContent = u.data.error; return; }
    const r = await post("player/textures", { slot: slotFolder, letters: st.letters });
    if (!r.ok) { note.textContent = r.data.error; return; }
    const want = Object.entries(u.data.textures).concat(Object.entries(u.data.lettering)).filter(([, w]) => w);
    await Promise.all(r.data.runs.map(async (run) => {
      let job = run;
      while (job.running && seq === st.seq) {
        await sleep(400);
        const s = await get("tex/job", { id: job.job });
        if (!s.ok) return;
        job = s.data;
      }
    }));
    if (seq !== st.seq) return;
    st.lettering = {};
    await Promise.all(want.map(async ([role, w]) => {
      const img = new Image();
      img.src = w.mine ? C + "player/mine?" + new URLSearchParams({ pack: w.pack, name: role, t: Date.now() })
        : C + "tex/picture?" + new URLSearchParams({ path: w.pack, i: w.index, kind: "scene" });
      try { await img.decode(); } catch (e) { return; }
      if (seq !== st.seq) return;
      if (role === "letters-color") st.lettering.letters = glyphs(img);
      else if (role === "numbers-color") st.lettering.numbers = glyphs(img);
      else if (role === "helmet-color") st.helmet = average(img);
      else {
        v.texture(role, opaque(img));   // a uniform texture's alpha is a paint mask, not see-through
      }
    }));
    for (const p of v.parts) if (p.role === "helmet") p.tint = st.helmet;
    refreshLettering();
    aim();
    const missing = want.length ? "" : "This uniform has none of the textures a player wears.";
    note.textContent = missing;
    note.hidden = !missing;
  }

  function opaque(img) {
    const c = document.createElement("canvas");
    c.width = img.naturalWidth; c.height = img.naturalHeight;
    const g = c.getContext("2d");
    g.drawImage(img, 0, 0);
    const d = g.getImageData(0, 0, c.width, c.height);
    for (let i = 3; i < d.data.length; i += 4) d.data[i] = 255;
    g.putImageData(d, 0, 0);
    return c;
  }

  function average(img) {
    const c = document.createElement("canvas");
    c.width = 16; c.height = 16;
    const g = c.getContext("2d");
    g.drawImage(img, 0, 0, 16, 16);
    const d = g.getImageData(0, 0, 16, 16).data;
    const s = [0, 0, 0];
    let a = 0;
    for (let i = 0; i < d.length; i += 4) {
      const wgt = d[i + 3] / 255;   // weighted by how opaque each pixel is
      for (let k = 0; k < 3; k++) s[k] += d[i + k] * wgt;
      a += wgt;
    }
    return a > 0 ? s.map((x) => x / a / 255) : [0.2, 0.2, 0.25];
  }

  function aim() {
    const v = st.view;
    if (!v) return;
    const helmet = st.shot === "helmet";
    v.hide((p) => (helmet ? p.role === "cap-color" : p.role === "helmet"));
    if (helmet) {
      v.centre = [HEAD.at[0], HEAD.at[1], HEAD.at[2]]; v.radius = 1; v.turnTo(0.55, 0.15, 1.6);
    } else {
      v.reset();
      v.turnTo(st.shot === "back" ? Math.PI : 0, 0.08, 2.3);
    }
  }

  return { render, state: st };
})();
