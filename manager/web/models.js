"use strict";
/* 3D MODELS screen: the game's models by group, a WebGL view of the picked one with its textures (our own small
 * renderer: drag turns, wheel zooms, right-drag or Shift-drag moves, double-click resets), OBJ exports, mesh changes
 * in a mod (hide, scale, replace with an OBJ, revert) and Bat Shapes. Loaded after app.js, create.js and sounds.js
 * (defer); adds its own pill and screen, and uses app.js's helpers (h, $, api, toast, confirmDialog, SCREENS, route)
 * and create.js's window.createShared (uploads, file picking, Saving-to line, exports dialog). Every request goes to
 * /api/create/models/ (app/modelsapi.py); textures are drawn through /api/create/tex/picture (kind "model"). */
(() => {
  const C = "/api/create/";
  const get = (path, query) => api(C + "models/" + path + (query ? "?" + new URLSearchParams(query) : ""));
  const post = (path, body) => api(C + "models/" + path, body);
  const shared = () => window.createShared;
  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
  const put = (el, ...kids) => el.replaceChildren(...kids.flat(Infinity).filter((k) => k !== null && k !== undefined && k !== false));
  const btn = (label, cls, onclick, title) => h("button", { class: "btn small " + (cls || "ghost"), type: "button",
    onclick, title: title || null }, label);
  const num = (n) => n.toLocaleString("en-US");

  // ---- pill and screen --------------------------------------------------------------------------------------------
  const builds = document.querySelector('#nav [data-screen="builds"]');
  builds.before(h("a", { class: "pill", href: "#models", "data-screen": "models" }, "3D MODELS"));
  SCREENS.push("models");
  const screen = h("section", { class: "screen create", id: "screen-models", hidden: true });
  $("main").append(screen);

  const st = { group: "bats", catalog: null, query: "", offset: 0, picked: null, info: null, seq: 0,
    mine: false, hq: false, selected: null, shapes: null, busy: false };
  const tabs = h("div", { class: "pick-tabs cr-tabs", role: "tablist" });
  const search = h("input", { class: "code-search", type: "search", placeholder: "Search every model",
    spellcheck: "false", "aria-label": "Search models" });
  const list = h("div", { class: "cr-list", role: "list" });
  const err = h("div", { class: "state-error", hidden: true });
  const side = h("aside", { class: "cr-side" });
  const canvas = h("canvas", { class: "mdl-canvas", "aria-label": "The picked model, drawn in 3D" });
  const viewNote = h("p", { class: "mdl-note", "aria-live": "polite" }, "Pick a model on the left.");
  const viewBar = h("div", { class: "mdl-bar" });
  screen.append(h("div", { class: "cr-top" }, tabs),
    h("div", { class: "cr-layout three mdl-layout" },
      h("section", { class: "panel cr-panel" },
        h("div", { class: "panel-head" }, h("h2", { class: "panel-h" }, "3D MODELS"),
          h("span", { class: "panel-count", id: "mdl-count" })),
        h("p", { class: "lib-hint" }, "The game's bats, balls, gear, bodies and props. Pick one to look at it, export it, or change it in your mod."),
        search, err, list),
      h("section", { class: "panel mdl-view" }, viewBar, h("div", { class: "mdl-stage" }, canvas, viewNote)),
      side));

  let timer = null;
  search.addEventListener("input", () => {
    clearTimeout(timer);
    timer = setTimeout(() => { st.query = search.value.trim(); load(); }, 300);
  });

  function renderTabs() {
    const groups = st.catalog ? st.catalog.groups : [];
    put(tabs, ...groups.map((g) => h("button", { class: "pill small" + (st.group === g.id && !st.query ? " active" : ""),
      type: "button", role: "tab", onclick: () => setGroup(g.id) }, `${g.label} (${num(g.count)})`)));
  }

  function setGroup(id) {
    st.group = id; st.query = ""; search.value = "";
    renderTabs();
    load();
  }

  async function loadCatalog() {
    put(list, h("p", { class: "panel-note cr-pad" }, "Reading the game's file list …"));
    const [r, s] = await Promise.all([get("catalog"), get("bat-shapes")]);
    if (!r.ok) { err.hidden = false; err.textContent = r.data.error; put(list); return; }
    st.catalog = r.data;
    st.shapes = s.ok ? s.data : null;
    renderTabs();
    load();
  }

  // ---- the list ---------------------------------------------------------------------------------------------------
  async function load(more) {
    const seq = ++st.seq;
    if (!more) st.offset = 0;
    const r = await get("list", { group: st.group, q: st.query, offset: st.offset });
    if (seq !== st.seq) return;
    err.hidden = r.ok;
    if (!r.ok) { err.textContent = r.data.error; put(list); return; }
    renderTabs();
    const rows = r.data.models.map((m) => h("button", { class: "cr-row mdl-row" + (st.picked === m.path ? " on" : ""),
      type: "button", "data-path": m.path, onclick: () => pick(m.path) },
      h("span", { class: "cr-row-name" }, m.name), h("span", { class: "cr-row-sub" }, m.folder)));
    if (!more && !rows.length) rows.push(h("p", { class: "field-hint cr-pad" }, st.query ? "No model matches that." : "No models here."));
    st.offset = r.data.offset + r.data.models.length;
    if (r.data.more) {
      const moreBtn = btn("SHOW MORE", "ghost snd-more", () => { moreBtn.remove(); load(true); }, "Shows the next models of this list.");
      rows.push(moreBtn);
    }
    if (more) list.append(...rows); else { put(list, ...rows); list.scrollTop = 0; }
    $("mdl-count").textContent = `${num(r.data.total)} ${r.data.total === 1 ? "MODEL" : "MODELS"}`;
  }

  // ---- the viewer -------------------------------------------------------------------------------------------------
  const view = { gl: null, prog: null, meshes: [], bounds: null, yaw: 0.7, pitch: 0.35, dist: 3, pan: [0, 0, 0],
    centre: [0, 0, 0], radius: 1, textures: new Map(), hidden: new Set(), drawPending: false, path: null };

  const VS = `attribute vec3 aPos; attribute vec3 aNrm; attribute vec2 aUv;
uniform mat4 uMvp; varying vec3 vN; varying vec3 vP; varying vec2 vUv;
void main() { vN = aNrm; vP = aPos; vUv = aUv; gl_Position = uMvp * vec4(aPos, 1.0); }`;
  const FS = `precision mediump float;
varying vec3 vN; varying vec3 vP; varying vec2 vUv;
uniform sampler2D uTex; uniform float uHasTex; uniform vec3 uTint; uniform vec3 uEye; uniform float uHQ; uniform float uPick;
void main() {
  vec3 n = normalize(vN); if (!gl_FrontFacing) n = -n;
  vec3 base = uHasTex > 0.5 ? texture2D(uTex, vUv).rgb : uTint;
  vec3 v = normalize(uEye - vP);
  vec3 key = normalize(v + vec3(0.3, 0.6, 0.0));
  float d = max(dot(n, key), 0.0);
  vec3 c;
  if (uHQ > 0.5) {
    vec3 fill = normalize(vec3(-0.5, 0.2, -0.6));
    float hemi = 0.5 + 0.5 * n.y;
    vec3 amb = mix(vec3(0.20, 0.18, 0.16), vec3(0.34, 0.38, 0.45), hemi);
    float spec = pow(max(dot(n, normalize(key + v)), 0.0), 48.0);
    float rim = pow(1.0 - max(dot(n, v), 0.0), 3.0);
    c = base * (amb + 0.85 * d + 0.25 * max(dot(n, fill), 0.0)) + vec3(0.22 * spec) + vec3(0.12 * rim);
    c = pow(c, vec3(0.92));
  } else {
    c = base * (0.38 + 0.68 * d);
  }
  c = mix(c, vec3(0.43, 0.94, 0.80), uPick * 0.28);
  gl_FragColor = vec4(c, 1.0);
}`;

  function initGl() {
    if (view.gl) return view.gl;
    const gl = canvas.getContext("webgl", { antialias: true, preserveDrawingBuffer: true, alpha: false });
    if (!gl) { viewNote.textContent = "This window can't draw 3D (WebGL is off), so models can't be shown here."; return null; }
    const sh = (type, src) => {
      const s = gl.createShader(type);
      gl.shaderSource(s, src);
      gl.compileShader(s);
      if (!gl.getShaderParameter(s, gl.COMPILE_STATUS)) throw new Error(gl.getShaderInfoLog(s));
      return s;
    };
    const p = gl.createProgram();
    gl.attachShader(p, sh(gl.VERTEX_SHADER, VS));
    gl.attachShader(p, sh(gl.FRAGMENT_SHADER, FS));
    gl.linkProgram(p);
    view.prog = p;
    view.loc = {};
    for (const a of ["aPos", "aNrm", "aUv"]) view.loc[a] = gl.getAttribLocation(p, a);
    for (const u of ["uMvp", "uTex", "uHasTex", "uTint", "uEye", "uHQ", "uPick"]) view.loc[u] = gl.getUniformLocation(p, u);
    view.gl = gl;
    return gl;
  }

  // 4x4 matrices, column-major
  function perspective(fovy, aspect, near, far) {
    const f = 1 / Math.tan(fovy / 2), nf = 1 / (near - far);
    return [f / aspect, 0, 0, 0, 0, f, 0, 0, 0, 0, (far + near) * nf, -1, 0, 0, 2 * far * near * nf, 0];
  }
  function lookAt(eye, at, up) {
    const sub = (a, b) => [a[0] - b[0], a[1] - b[1], a[2] - b[2]];
    const norm = (a) => { const l = Math.hypot(...a) || 1; return a.map((x) => x / l); };
    const cross = (a, b) => [a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]];
    const dot = (a, b) => a[0] * b[0] + a[1] * b[1] + a[2] * b[2];
    const z = norm(sub(eye, at)), x = norm(cross(up, z)), y = cross(z, x);
    return [x[0], y[0], z[0], 0, x[1], y[1], z[1], 0, x[2], y[2], z[2], 0, -dot(x, eye), -dot(y, eye), -dot(z, eye), 1];
  }
  function mul(a, b) {
    const o = new Array(16).fill(0);
    for (let c = 0; c < 4; c++) for (let r = 0; r < 4; r++) for (let k = 0; k < 4; k++) o[c * 4 + r] += a[k * 4 + r] * b[c * 4 + k];
    return o;
  }

  function eye() {
    const t = [view.centre[0] + view.pan[0], view.centre[1] + view.pan[1], view.centre[2] + view.pan[2]];
    const d = view.dist * view.radius;
    return { t, e: [t[0] + d * Math.cos(view.pitch) * Math.sin(view.yaw), t[1] + d * Math.sin(view.pitch),
      t[2] + d * Math.cos(view.pitch) * Math.cos(view.yaw)] };
  }

  function draw() {
    view.drawPending = false;
    const gl = view.gl;
    if (!gl) return;
    const scale = (window.devicePixelRatio || 1) * (st.hq ? 2 : 1);
    const w = Math.max(1, Math.round(canvas.clientWidth * scale)), hh = Math.max(1, Math.round(canvas.clientHeight * scale));
    if (canvas.width !== w || canvas.height !== hh) { canvas.width = w; canvas.height = hh; }
    gl.viewport(0, 0, w, hh);
    gl.clearColor(0.06, 0.09, 0.14, 1);
    gl.clear(gl.COLOR_BUFFER_BIT | gl.DEPTH_BUFFER_BIT);
    if (!view.meshes.length) return;
    gl.enable(gl.DEPTH_TEST);
    gl.useProgram(view.prog);
    const { t, e } = eye();
    const r = view.radius;
    const proj = perspective(0.75, w / hh, Math.max(r * view.dist * 0.01, 1e-4), r * view.dist * 4 + r * 4);
    gl.uniformMatrix4fv(view.loc.uMvp, false, new Float32Array(mul(proj, lookAt(e, t, [0, 1, 0]))));
    gl.uniform3fv(view.loc.uEye, e);
    gl.uniform1f(view.loc.uHQ, st.hq ? 1 : 0);
    for (const m of view.meshes) {
      if (view.hidden.has(m.index) || !m.count) continue;
      gl.bindBuffer(gl.ARRAY_BUFFER, m.pos);
      gl.enableVertexAttribArray(view.loc.aPos);
      gl.vertexAttribPointer(view.loc.aPos, 3, gl.FLOAT, false, 0, 0);
      gl.bindBuffer(gl.ARRAY_BUFFER, m.nrm);
      gl.enableVertexAttribArray(view.loc.aNrm);
      gl.vertexAttribPointer(view.loc.aNrm, 3, gl.FLOAT, false, 0, 0);
      gl.bindBuffer(gl.ARRAY_BUFFER, m.uv);
      gl.enableVertexAttribArray(view.loc.aUv);
      gl.vertexAttribPointer(view.loc.aUv, 2, gl.FLOAT, false, 0, 0);
      const tex = m.texture ? view.textures.get(m.texture) : null;
      gl.activeTexture(gl.TEXTURE0);
      gl.bindTexture(gl.TEXTURE_2D, tex && tex.gl ? tex.gl : null);
      gl.uniform1i(view.loc.uTex, 0);
      gl.uniform1f(view.loc.uHasTex, tex && tex.gl ? 1 : 0);
      gl.uniform3fv(view.loc.uTint, [0.62, 0.64, 0.66]);
      gl.uniform1f(view.loc.uPick, st.selected === m.index ? 1 : 0);
      gl.bindBuffer(gl.ELEMENT_ARRAY_BUFFER, m.idx);
      gl.drawElements(gl.TRIANGLES, m.count, gl.UNSIGNED_SHORT, 0);
    }
  }
  const redraw = () => { if (!view.drawPending) { view.drawPending = true; requestAnimationFrame(draw); } };

  function freeMeshes() {
    const gl = view.gl;
    for (const m of view.meshes) for (const b of [m.pos, m.nrm, m.uv, m.idx]) gl.deleteBuffer(b);
    view.meshes = [];
  }

  function resetView() {
    const b = view.bounds;
    if (!b) return;
    view.centre = [(b[0] + b[3]) / 2, (b[1] + b[4]) / 2, (b[2] + b[5]) / 2];
    view.radius = Math.max(Math.hypot(b[3] - b[0], b[4] - b[1], b[5] - b[2]) / 2, 1e-3);
    view.pan = [0, 0, 0];
    view.dist = 2.6;
    view.pitch = 0.3;
    // look across the longest side, so a bat lies across the view
    const ext = [b[3] - b[0], b[4] - b[1], b[5] - b[2]];
    view.yaw = ext[2] > ext[0] && ext[2] > ext[1] ? Math.PI / 2 : 0.6;
    redraw();
  }

  async function loadGeometry(path, mine) {
    const gl = initGl();
    if (!gl) return false;
    viewNote.hidden = false;
    viewNote.textContent = "Reading the model …";
    let resp;
    try {
      resp = await fetch(C + "models/geometry?" + new URLSearchParams({ path, mine: mine ? "1" : "" }));
    } catch (e) {
      viewNote.textContent = "The manager is not answering.";
      return false;
    }
    if (!resp.ok) {
      const data = await resp.json().catch(() => ({}));
      viewNote.textContent = data.error || "The model could not be read.";
      freeMeshes(); redraw();
      return false;
    }
    const buf = await resp.arrayBuffer();
    if (st.picked !== path) return false;
    const dv = new DataView(buf);
    const n = dv.getUint32(4, true);
    const head = JSON.parse(new TextDecoder().decode(new Uint8Array(buf, 8, n)));
    const base = 8 + n;
    freeMeshes();
    const mk = (target, data) => { const b = gl.createBuffer(); gl.bindBuffer(target, b); gl.bufferData(target, data, gl.STATIC_DRAW); return b; };
    for (const m of head.meshes) {
      const v = m.vertices;
      const pos = new Float32Array(buf, base + m.pos, v * 3);
      const nrm = m.nrm >= 0 ? new Float32Array(buf, base + m.nrm, v * 3) : new Float32Array(v * 3).fill(0).map((_, i) => (i % 3 === 1 ? 1 : 0));
      const uv = m.uv >= 0 ? new Float32Array(buf, base + m.uv, v * 2) : new Float32Array(v * 2);
      const idx = new Uint16Array(buf, base + m.idx, m.triangles * 3);
      const info = st.info && st.info.meshes[m.index];
      view.meshes.push({ index: m.index, count: m.triangles * 3, pos: mk(gl.ARRAY_BUFFER, pos), nrm: mk(gl.ARRAY_BUFFER, nrm),
        uv: mk(gl.ARRAY_BUFFER, uv), idx: mk(gl.ELEMENT_ARRAY_BUFFER, idx), texture: info ? info.colour : null });
    }
    const keep = view.path === path;
    view.path = path;
    view.bounds = head.bounds;
    if (!keep) resetView(); else redraw();
    viewNote.hidden = true;
    loadTextures();
    return true;
  }

  async function loadTextures() {
    const f = st.info;
    if (!f) return;
    for (const [name, where] of Object.entries(f.textures)) {
      if (!where) continue;
      const key = name;
      const have = view.textures.get(key);
      if (have && have.where === `${where.pack}#${where.index}`) continue;
      view.textures.set(key, { where: `${where.pack}#${where.index}`, gl: null });
      drawTexture(key, where).catch(() => {});
    }
  }

  async function drawTexture(key, where) {
    let r = await api(C + "tex/picture", { path: where.pack, index: where.index, kind: "model" });
    if (!r.ok) return;
    let job = r.data;
    while (job.running) {
      await sleep(400);
      r = await api(C + "tex/job?" + new URLSearchParams({ id: job.job }));
      if (!r.ok) return;
      job = r.data;
    }
    if (!job.ready.includes(where.index)) return;
    const img = new Image();
    img.src = C + "tex/picture?" + new URLSearchParams({ path: where.pack, i: where.index, kind: "model" });
    await img.decode();
    const gl = view.gl;
    // WebGL 1 repeats and mipmaps only square-of-two sizes: draw the picture onto one first
    const pot = (x) => Math.min(1024, 2 ** Math.round(Math.log2(Math.max(1, x))));
    const c = document.createElement("canvas");
    c.width = pot(img.naturalWidth); c.height = pot(img.naturalHeight);
    c.getContext("2d").drawImage(img, 0, 0, c.width, c.height);
    const t = gl.createTexture();
    gl.bindTexture(gl.TEXTURE_2D, t);
    gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, gl.RGBA, gl.UNSIGNED_BYTE, c);
    gl.generateMipmap(gl.TEXTURE_2D);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.LINEAR_MIPMAP_LINEAR);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_S, gl.REPEAT);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_T, gl.REPEAT);
    const held = view.textures.get(key);
    if (held && held.where === `${where.pack}#${where.index}`) held.gl = t; else gl.deleteTexture(t);
    redraw();
  }

  // turning, zooming, moving
  let drag = null;
  canvas.addEventListener("contextmenu", (ev) => ev.preventDefault());
  canvas.addEventListener("pointerdown", (ev) => {
    drag = { x: ev.clientX, y: ev.clientY, pan: ev.button === 2 || ev.shiftKey };
    canvas.setPointerCapture(ev.pointerId);
  });
  canvas.addEventListener("pointermove", (ev) => {
    if (!drag) return;
    const dx = ev.clientX - drag.x, dy = ev.clientY - drag.y;
    drag.x = ev.clientX; drag.y = ev.clientY;
    if (drag.pan) {
      const s = view.radius * view.dist * 0.0022;
      const right = [Math.cos(view.yaw), 0, -Math.sin(view.yaw)];
      const up = [-Math.sin(view.pitch) * Math.sin(view.yaw), Math.cos(view.pitch), -Math.sin(view.pitch) * Math.cos(view.yaw)];
      for (let k = 0; k < 3; k++) view.pan[k] += (-dx * right[k] + dy * up[k]) * s;
    } else {
      view.yaw -= dx * 0.01;
      view.pitch = Math.max(-1.5, Math.min(1.5, view.pitch + dy * 0.01));
    }
    redraw();
  });
  canvas.addEventListener("pointerup", () => { drag = null; });
  canvas.addEventListener("wheel", (ev) => {
    ev.preventDefault();
    view.dist = Math.max(0.15, Math.min(40, view.dist * Math.exp(ev.deltaY * 0.0012)));
    redraw();
  }, { passive: false });
  canvas.addEventListener("dblclick", resetView);
  new ResizeObserver(redraw).observe(canvas);

  function saveImage() {
    if (!view.meshes.length) return;
    draw();
    canvas.toBlob((blob) => {
      if (!blob) { toast("The picture could not be made.", true); return; }
      const a = h("a", { href: URL.createObjectURL(blob), download: `${st.info ? st.info.name : "model"}.png` });
      document.body.append(a);
      a.click();
      setTimeout(() => { URL.revokeObjectURL(a.href); a.remove(); }, 2000);
    }, "image/png");
  }

  function renderBar() {
    const f = st.info;
    put(viewBar,
      h("div", { class: "mdl-looks", role: "group", "aria-label": "Look" },
        h("button", { class: "pill small" + (st.hq ? "" : " active"), type: "button", title: "Draws the model quickly with plain light.",
          onclick: () => { st.hq = false; renderBar(); redraw(); } }, "STANDARD"),
        h("button", { class: "pill small" + (st.hq ? " active" : ""), type: "button", title: "Draws the model with shine and softer light at twice the detail.",
          onclick: () => { st.hq = true; renderBar(); redraw(); } }, "HIGH QUALITY")),
      f && f.in_mod ? h("div", { class: "mdl-looks", role: "group", "aria-label": "Which copy" },
        h("button", { class: "pill small" + (st.mine ? "" : " active"), type: "button", title: "Shows the model as the game has it.",
          onclick: () => { st.mine = false; renderBar(); loadGeometry(f.path, false); } }, "GAME'S"),
        h("button", { class: "pill small" + (st.mine ? " active" : ""), type: "button", title: "Shows your mod's copy of the model.",
          onclick: () => { st.mine = true; renderBar(); loadGeometry(f.path, true); } }, "MINE")) : null,
      h("span", { class: "mdl-spacer" }),
      btn("RESET VIEW", "ghost", resetView, "Puts the view back to the start (double-click the model does too)."),
      btn("SAVE IMAGE", "mint", saveImage, "Saves what the view shows as a PNG in your Downloads folder."));
  }

  // ---- the inspector ----------------------------------------------------------------------------------------------
  async function pick(path, keepView) {
    st.picked = path;
    for (const r of list.querySelectorAll(".mdl-row")) r.classList.toggle("on", r.dataset.path === path);
    const r = await get("info", { path });
    if (st.picked !== path) return;
    if (!r.ok) { toast(r.data.error, true); return; }
    st.info = r.data;
    if (!keepView) {
      st.selected = null; view.hidden.clear(); st.mine = r.data.in_mod;
      // the bat file holds every bat style in the same place: show the plain bat first
      if (r.data.bat) for (const m of r.data.meshes) if (m.index > 0) view.hidden.add(m.index);
    }
    if (!r.data.in_mod) st.mine = false;
    renderSide();
    renderBar();
    await loadGeometry(path, st.mine);
  }

  const status = h("p", { class: "field-hint snd-status", "aria-live": "polite" });

  function meshRow(m) {
    const shown = !view.hidden.has(m.index);
    const eyeBox = h("input", { type: "checkbox", checked: shown, title: "Shows or hides this part in the view only.",
      "aria-label": `Show ${m.name} in the view`, onchange: (ev) => {
        if (ev.target.checked) view.hidden.delete(m.index); else view.hidden.add(m.index);
        redraw();
      } });
    return h("div", { class: "mdl-mesh" + (st.selected === m.index ? " on" : "") },
      eyeBox,
      h("button", { class: "mdl-mesh-name", type: "button", onclick: () => { st.selected = st.selected === m.index ? null : m.index; renderSide(); redraw(); } },
        h("span", {}, m.name),
        h("span", { class: "cr-row-sub" }, m.why ? "can't be shown" : m.hidden ? "hidden in the game" : `${num(m.vertices)} corners`)));
  }

  function renderSide() {
    const f = st.info;
    if (!f) { put(side, h("p", { class: "panel-note" }, "Pick a model on the left.")); return; }
    const sel = st.selected !== null ? f.meshes[st.selected] : null;
    const scaleIn = (axis) => h("label", { class: "mdl-scale" }, axis,
      h("input", { type: "number", step: "0.05", min: "0.01", max: "100", value: "1", "data-axis": axis.toLowerCase() }));
    const scaleBox = h("div", { class: "mdl-scales" }, scaleIn("X"), scaleIn("Y"), scaleIn("Z"));
    const fit = h("input", { type: "checkbox", id: "mdl-fit", checked: true });
    put(side,
      h("h3", { class: "card-title cr-title" }, f.name),
      h("p", { class: "panel-path" }, f.path),
      f.in_mod ? h("p", { class: "cr-badge" }, "YOUR MOD HAS ITS OWN COPY") : null,
      f.why ? h("p", { class: "cr-badge warn" }, f.why) : null,
      h("h4", { class: "cr-h" }, "PARTS"),
      h("div", { class: "mdl-meshes" }, f.meshes.map(meshRow)),
      sel ? h("div", { class: "mdl-box" },
        h("h4", { class: "cr-h" }, sel.name.toUpperCase()),
        h("p", { class: "field-hint" }, sel.colour ? `Texture: ${sel.colour}` + (f.textures[sel.colour] ? "" : " (not found beside the model)") : "No colour texture."),
        h("div", { class: "cr-actions" },
          sel.why ? null : btn("EXPORT OBJ", "ghost", () => exportObj(sel.index), "Saves this part as an OBJ file, with its texture, in your Downloads folder."),
          f.editable ? btn("HIDE MESH", "ghost", () => edit("hide", { mesh: sel.index }, `${sel.name} is hidden`), "Makes this part disappear in the game.") : null,
          f.editable && f.in_mod ? btn("REVERT", "ghost", () => edit("revert", { mesh: sel.index }, `${sel.name} is back the way the game has it`), "Puts this part back the way the game has it.") : null),
        f.editable ? [
          h("p", { class: "field-hint" }, "Scale: 1 keeps the size, 2 makes it twice as big along that direction."),
          scaleBox,
          h("div", { class: "cr-actions" }, btn("SCALE", "mint", () => {
            const v = {};
            for (const i of scaleBox.querySelectorAll("input")) v[i.dataset.axis] = Number(i.value);
            edit("scale", { mesh: sel.index, ...v }, `${sel.name} is scaled`);
          }, "Makes this part bigger or smaller along each direction.")),
          h("label", { class: "field check mdl-fit", for: "mdl-fit" }, fit, " Fit to the original mesh size"),
          h("div", { class: "cr-actions" }, btn("REPLACE WITH OBJ", "mint", () => replace(sel, fit.checked), "Puts an OBJ file you pick in place of this part.")),
        ] : null) : f.meshes.length ? h("p", { class: "field-hint" }, "Click a part's name to export or change it.") : null,
      h("h4", { class: "cr-h" }, "THE WHOLE MODEL"),
      h("div", { class: "cr-actions" },
        btn("EXPORT ALL AS OBJ", "ghost", () => exportObj(null), "Saves every part as one OBJ file, with the textures, in your Downloads folder."),
        f.in_mod ? btn("PUT BACK THE ORIGINAL", "ghost danger", putBack, "Takes your mod's copy of this model out.") : null),
      f.bat && st.shapes ? batBox(f) : null,
      status,
      shared() ? shared().savingLine(f.saving, () => pick(f.path, true)) : null);
  }

  function batBox(f) {
    const presets = st.shapes.presets;
    let chosen = st.shapePreset || presets[1].id;
    const about = h("p", { class: "field-hint" });
    const chips = h("div", { class: "cr-tabs" });
    const showChips = () => {
      put(chips, presets.map((p) => h("button", { class: "pill small" + (p.id === chosen ? " active" : ""), type: "button",
        onclick: () => { chosen = st.shapePreset = p.id; showChips(); } }, p.label.toUpperCase())));
      about.textContent = presets.find((p) => p.id === chosen).about;
    };
    showChips();
    const [lo, hi] = st.shapes.thickness;
    const label = h("span", { class: "mdl-thick-v" });
    const slider = h("input", { type: "range", min: lo, max: hi, step: "0.05", value: st.shapeThickness || 1,
      "aria-label": "Thickness", oninput: () => { label.textContent = Math.round(slider.value * 100) + "%"; } });
    label.textContent = Math.round(slider.value * 100) + "%";
    return h("div", { class: "mdl-box" },
      h("h4", { class: "cr-h" }, "BAT SHAPES"),
      h("p", { class: "field-hint" }, "Gives every bat in the game a new shape; skins and logos stay where they are on the bat. This replaces any other change you made to the bat."),
      chips, about,
      h("label", { class: "mdl-thick" }, "Thickness ", slider, label),
      h("div", { class: "cr-actions" },
        btn("RESHAPE EVERY BAT", "mint", () => {
          st.shapeThickness = Number(slider.value);
          edit("bat-shape", { preset: chosen, thickness: Number(slider.value) }, "Every bat has its new shape", true);
        }, "Puts the new shape on every bat, in your mod."),
        f.in_mod ? btn("PUT THE BATS BACK", "ghost", putBack, "Takes your mod's bats out; the game's own come back.") : null));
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

  async function exportObj(mesh) {
    const f = st.info;
    status.textContent = "Exporting (the textures take a few seconds) …";
    try {
      const r = await post("export", { path: f.path, mesh, mine: st.mine });
      if (!r.ok) throw new Error(r.data.error);
      const done = await waitJob(r.data);
      status.textContent = "";
      shared().exportsDone(`Saved ${done.saved_to}.` + (done.notes.length ? " " + done.notes.join(" ") : ""));
    } catch (e) {
      status.textContent = "";
      toast(e.message, true);
    }
  }

  async function edit(op, body, said, whole) {
    const f = st.info;
    if (st.busy) return;
    st.busy = true;
    status.textContent = "Saving the change …";
    try {
      const r = await post(op, { path: f.path, ...body });
      if (!r.ok) throw new Error(r.data.error);
      status.textContent = "";
      if (r.data.same_as_game) {
        toast(`${said}. The model is now the same as the game's, so your mod's copy was taken out.`);
      } else {
        const when = r.data.mod_on === false ? `${r.data.mod} is switched off, so it goes into the game once you switch it on.`
          : "It goes into the game at your next Play.";
        toast(`${said}, saved in ${r.data.mod}. ${when}`);
      }
      st.mine = !r.data.same_as_game;
      await pick(f.path, !whole);
    } catch (e) {
      status.textContent = "";
      toast(e.message, true);
    } finally {
      st.busy = false;
    }
  }

  async function replace(sel, fit) {
    const file = await shared().pickFile(".obj");
    if (!file) return;
    status.textContent = "Sending the OBJ …";
    let up;
    try {
      up = await shared().upload(file, false);
    } catch (e) {
      status.textContent = "";
      toast(e.message, true);
      return;
    }
    await edit("replace", { mesh: sel.index, upload: up, fit }, `${sel.name} is replaced`);
  }

  async function putBack() {
    const f = st.info;
    if (!await confirmDialog(`Takes your mod's copy of ${f.name} out; the game's own model comes back at your next Play.`, "PUT BACK THE ORIGINAL")) return;
    const r = await post("put-back", { path: f.path });
    if (!r.ok) { toast(r.data.error, true); return; }
    st.mine = false;
    pick(f.path, true);
  }

  let started = false;
  function onRoute() {
    const want = location.hash.replace("#", "");
    if (want !== "models") return;
    if (!started) { started = true; loadCatalog(); renderSide(); renderBar(); }
    redraw();
  }
  window.addEventListener("hashchange", onRoute);
  if (location.hash.replace("#", "") === "models") route();
  onRoute();
})();
