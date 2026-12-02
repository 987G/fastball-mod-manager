"use strict";
/* ON A BAT (TEXTURES > BATS, the inspector's ON A BAT view): the game's bat model (NSW/OBJECTS/G4GAMEBAT.MOD, read
 * through /api/create/models/...) wearing the picked bat texture, the game's own or the mod's picture. Only the bat shape
 * that uses that texture is drawn (the plain bat when none does) with its grip. Loaded before create.js (defer), which
 * adds the view when window.BatView exists; uses view3d.js and app.js's helpers.
 * BatView.meshFor(meshes, name) -> the mesh (from models/info) to put the picture on.
 * BatView.render(stage, {name, src, onNote}) draws it into `stage` (a canvas made once and kept). */
window.BatView = (() => {
  const C = "/api/create/";
  const BAT = "NSW/OBJECTS/G4GAMEBAT.MOD";
  const GRIP = [0.16, 0.16, 0.18];
  const st = { view: null, canvas: null, geo: null, info: null, seq: 0 };

  /** The mesh whose colour texture is `name` (any case), else the one called "bat", else the first with a colour. */
  function meshFor(meshes, name) {
    const low = String(name || "").toLowerCase();
    return meshes.find((m) => m.colour && m.colour.toLowerCase() === low)
      || meshes.find((m) => m.name === "bat") || meshes.find((m) => m.colour) || null;
  }

  /** The grip drawn with a bat shape: "batGrip_Cross" with the plain shapes, "batGrip_Cross_Axe" with the axe one. */
  function gripFor(meshes, bat) {
    const axe = bat && /_Axe$/i.test(bat.name);
    return meshes.find((m) => m.name === (axe ? "batGrip_Cross_Axe" : "batGrip_Cross")) || null;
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

  async function render(stage, opts) {
    const seq = ++st.seq;
    const note = opts.onNote || (() => {});
    const canvas = st.canvas || (st.canvas = h("canvas", { class: "mdl-canvas bat-canvas", "aria-label": "The texture on the game's bat, in 3D" }));
    stage.replaceChildren(canvas);
    if (!st.view) {
      try {
        st.view = View3D.create(canvas, { clear: [0.10, 0.13, 0.18],
          onLost: () => note("The 3D view ran out of graphics memory; press F5 and open ON A BAT again.") });
      } catch (e) { st.view = null; }
      if (!st.view) { note("This window can't draw 3D (WebGL is off), so the bat can't be shown here."); return; }
    }
    const v = st.view;
    note("Reading the game's bat …");
    if (!st.info) {
      const r = await api(C + "models/info?" + new URLSearchParams({ path: BAT }));
      if (!r.ok) { note(r.data.error || "The game's bat could not be read."); return; }
      st.info = r.data;
    }
    if (!st.geo) {
      const resp = await fetch(C + "models/geometry?" + new URLSearchParams({ path: BAT }));
      if (!resp.ok) { const d = await resp.json().catch(() => ({})); note(d.error || "The game's bat could not be read."); return; }
      st.geo = await resp.arrayBuffer();
    }
    if (seq !== st.seq) return;
    const bat = meshFor(st.info.meshes, opts.name);
    const grip = gripFor(st.info.meshes, bat);
    const show = new Set([bat, grip].filter(Boolean).map((m) => m.index));
    v.load(st.geo, (m) => ({ texture: bat && m.index === bat.index ? "picture" : null,
      tint: bat && m.index === bat.index ? [1, 1, 1] : GRIP }));
    v.hide((p) => !show.has(p.meta.index));
    const shown = v.parts.filter((p) => show.has(p.meta.index));
    if (shown.length) {   // framed on what is drawn, not on every bat shape in the file
      const lo = [0, 1, 2].map((k) => Math.min(...shown.map((p) => p.lo[k])));
      const hi = [0, 1, 2].map((k) => Math.max(...shown.map((p) => p.hi[k])));
      v.frame(lo, hi, { yaw: -1.45, pitch: 0.12, dist: 1.45 });   // from the side, grip on the left
    }
    const img = new Image();
    img.src = opts.src;
    try { await img.decode(); } catch (e) { if (seq === st.seq) note("The picture could not be drawn on the bat."); return; }
    if (seq !== st.seq) return;
    v.texture("picture", opaque(img));
    note(bat && bat.colour && bat.colour.toLowerCase() === String(opts.name).toLowerCase()
      ? "Drag to turn the bat." : "Shown on the game's plain bat shape; drag to turn it.");
  }

  return { meshFor, gripFor, render, state: st };
})();
