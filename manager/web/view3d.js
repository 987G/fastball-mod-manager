"use strict";
/* A small shared WebGL 1 viewer for the 3D STADIUMS screen (stadiums.js) and ON A PLAYER (player3d.js).
 * View3D.create(canvas, opts) -> viewer:
 *   load(buffer, perMesh)   frees the last parts and textures, then reads an MDL1 answer (app/models3d.geometry's layout; extra "uv2"/"uv3" offsets are read
 *                           too) into GPU buffers; perMesh(meta) -> {texture, tint, alphaCut, layers} for each part
 *   add(mesh)               a part made in the page: {positions, normals, uvs, indices (Uint16Array), texture, tint}
 *   texture(key, source)    a picture (Image / canvas) as a texture; key names it for parts and layers
 *   hide(predicate)         which parts are not drawn (redraws)
 *   mode("orbit" | "fly")   drag turns round the middle / fly through with W A S D, Q / E down and up, drag looks
 *   look(eye, target)       puts the camera there;  reset()  back to the start;  save(name)  the view as a PNG
 *   pickAt(x, y)            the part under that point of the canvas (index into the parts) or -1
 * opts.onPick(index, event) is called on a click that did not drag; opts.onLost() when the window's graphics memory ran
 * out (the WebGL context was lost: the view stays empty until the page is opened again). Layers: up to two pictures laid over a part
 * through its uv2 / uv3 set: {uv: 2 | 3, texture, rect: [u0, v0, u1, v1]} (the rect of the UV set the picture
 * covers). Nothing here talks to the manager. */
window.View3D = (() => {
  const VS = `attribute vec3 aPos; attribute vec3 aNrm; attribute vec2 aUv; attribute vec2 aUv2; attribute vec2 aUv3;
uniform mat4 uMvp; varying vec3 vN; varying vec3 vP; varying vec2 vUv; varying vec2 vUv2; varying vec2 vUv3;
void main() { vN = aNrm; vP = aPos; vUv = aUv; vUv2 = aUv2; vUv3 = aUv3; gl_Position = uMvp * vec4(aPos, 1.0); }`;
  const FS = `precision mediump float;
varying vec3 vN; varying vec3 vP; varying vec2 vUv; varying vec2 vUv2; varying vec2 vUv3;
uniform sampler2D uTex; uniform sampler2D uL1; uniform sampler2D uL2;
uniform float uHasTex; uniform vec3 uTint; uniform vec3 uEye; uniform float uCut; uniform float uPick;
uniform vec4 uR1; uniform vec4 uR2; uniform float uHasL1; uniform float uHasL2;
vec4 layer(sampler2D t, vec2 uv, vec4 r) {
  vec2 q = (uv - r.xy) / (r.zw - r.xy);
  if (q.x < 0.0 || q.y < 0.0 || q.x > 1.0 || q.y > 1.0) return vec4(0.0);
  return texture2D(t, q);
}
void main() {
  vec4 b = uHasTex > 0.5 ? texture2D(uTex, vUv) : vec4(uTint, 1.0);
  if (uCut > 0.0 && b.a < uCut) discard;
  vec3 base = b.rgb * (uHasTex > 0.5 ? uTint : vec3(1.0));
  if (uHasL1 > 0.5) { vec4 l = layer(uL1, vUv2, uR1); base = mix(base, l.rgb, l.a); }
  if (uHasL2 > 0.5) { vec4 l = layer(uL2, vUv3, uR2); base = mix(base, l.rgb, l.a); }
  vec3 n = normalize(vN); if (!gl_FrontFacing) n = -n;
  vec3 v = normalize(uEye - vP);
  float d = max(dot(n, normalize(v + vec3(0.25, 0.7, 0.1))), 0.0);
  float hemi = 0.5 + 0.5 * n.y;
  vec3 c = base * (0.30 + 0.18 * hemi + 0.62 * d);
  c = mix(c, vec3(0.43, 0.94, 0.80), uPick * 0.35);
  gl_FragColor = vec4(c, 1.0);
}`;
  const PICK_FS = `precision mediump float; uniform vec3 uId; uniform sampler2D uTex; uniform float uCut; varying vec2 vUv;
void main() { if (uCut > 0.0 && texture2D(uTex, vUv).a < uCut) discard; gl_FragColor = vec4(uId, 1.0); }`;

  function perspective(fovy, aspect, near, far) {
    const f = 1 / Math.tan(fovy / 2), nf = 1 / (near - far);
    return [f / aspect, 0, 0, 0, 0, f, 0, 0, 0, 0, (far + near) * nf, -1, 0, 0, 2 * far * near * nf, 0];
  }
  const sub = (a, b) => [a[0] - b[0], a[1] - b[1], a[2] - b[2]];
  const norm = (a) => { const l = Math.hypot(...a) || 1; return a.map((x) => x / l); };
  const cross = (a, b) => [a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]];
  const dot = (a, b) => a[0] * b[0] + a[1] * b[1] + a[2] * b[2];
  function lookAt(eye, at, up) {
    const z = norm(sub(eye, at)), x = norm(cross(up, z)), y = cross(z, x);
    return [x[0], y[0], z[0], 0, x[1], y[1], z[1], 0, x[2], y[2], z[2], 0, -dot(x, eye), -dot(y, eye), -dot(z, eye), 1];
  }
  function mul(a, b) {
    const o = new Array(16).fill(0);
    for (let c = 0; c < 4; c++) for (let r = 0; r < 4; r++) for (let k = 0; k < 4; k++) o[c * 4 + r] += a[k * 4 + r] * b[c * 4 + k];
    return o;
  }
  const pot = (x) => Math.min(2048, 2 ** Math.round(Math.log2(Math.max(1, x))));

  function create(canvas, opts = {}) {
    const gl = canvas.getContext("webgl", { antialias: true, preserveDrawingBuffer: true, alpha: false });
    const v = { gl, parts: [], textures: new Map(), hidden: () => false, mode: "orbit", yaw: 0.6, pitch: 0.3,
      dist: 2.6, centre: [0, 0, 0], radius: 1, eye: [0, 0, 0], selected: -1, pending: false, keys: new Set(),
      start: null, clear: opts.clear || [0.06, 0.09, 0.14] };
    if (!gl) return null;
    const ext = gl.getExtension("OES_element_index_uint");
    const shader = (type, src) => {
      const s = gl.createShader(type);
      gl.shaderSource(s, src);
      gl.compileShader(s);
      if (!gl.getShaderParameter(s, gl.COMPILE_STATUS)) throw new Error(gl.getShaderInfoLog(s));
      return s;
    };
    const program = (fs, attrs, unis) => {
      const p = gl.createProgram();
      gl.attachShader(p, shader(gl.VERTEX_SHADER, VS));
      gl.attachShader(p, shader(gl.FRAGMENT_SHADER, fs));
      gl.linkProgram(p);
      const loc = { p };
      for (const a of attrs) loc[a] = gl.getAttribLocation(p, a);
      for (const u of unis) loc[u] = gl.getUniformLocation(p, u);
      return loc;
    };
    const main = program(FS, ["aPos", "aNrm", "aUv", "aUv2", "aUv3"],
      ["uMvp", "uTex", "uL1", "uL2", "uHasTex", "uTint", "uEye", "uCut", "uPick", "uR1", "uR2", "uHasL1", "uHasL2"]);
    const pick = program(PICK_FS, ["aPos", "aNrm", "aUv", "aUv2", "aUv3"], ["uMvp", "uId", "uTex", "uCut"]);
    const buf = (target, data) => { const b = gl.createBuffer(); gl.bindBuffer(target, b); gl.bufferData(target, data, gl.STATIC_DRAW); return b; };

    function free() {
      for (const p of v.parts) for (const b of [p.pos, p.nrm, p.uv, p.uv2, p.uv3, p.idx]) if (b) gl.deleteBuffer(b);
      v.parts = [];
      for (const t of v.textures.values()) gl.deleteTexture(t);   // one park's (or player's) textures at a time
      v.textures.clear();
    }
    v.free = free;
    canvas.addEventListener("webglcontextlost", (ev) => {
      ev.preventDefault();
      v.lost = true;
      if (opts.onLost) opts.onLost();
    });

    function addPart(meta, pos, nrm, uv, uv2, uv3, idx, extra) {
      const n = pos.length / 3;
      v.parts.push(Object.assign({ index: v.parts.length, meta, count: idx.length, wide: idx instanceof Uint32Array,
        pos: buf(gl.ARRAY_BUFFER, pos), nrm: buf(gl.ARRAY_BUFFER, nrm || new Float32Array(n * 3).map((_, i) => (i % 3 === 1 ? 1 : 0))),
        uv: buf(gl.ARRAY_BUFFER, uv || new Float32Array(n * 2)), uv2: uv2 ? buf(gl.ARRAY_BUFFER, uv2) : null,
        uv3: uv3 ? buf(gl.ARRAY_BUFFER, uv3) : null, idx: buf(gl.ELEMENT_ARRAY_BUFFER, idx),
        lo: bounds(pos, 0), hi: bounds(pos, 1) }, extra || {}));
    }
    function bounds(pos, hi) {
      const out = hi ? [-Infinity, -Infinity, -Infinity] : [Infinity, Infinity, Infinity];
      for (let i = 0; i < pos.length; i += 3) for (let k = 0; k < 3; k++) out[k] = hi ? Math.max(out[k], pos[i + k]) : Math.min(out[k], pos[i + k]);
      return out;
    }

    v.load = (buffer, perMesh) => {
      free();
      const dv = new DataView(buffer);
      const n = dv.getUint32(4, true);
      const head = JSON.parse(new TextDecoder().decode(new Uint8Array(buffer, 8, n)));
      const base = 8 + n;
      for (const m of head.meshes) {
        const c = m.vertices;
        const f = (at, k) => (at >= 0 && at !== undefined ? new Float32Array(buffer, base + at, c * k) : null);
        addPart(m, f(m.pos, 3), f(m.nrm, 3), f(m.uv, 2), f(m.uv2, 2), f(m.uv3, 2),
          new Uint16Array(buffer, base + m.idx, m.triangles * 3), perMesh ? perMesh(m) : {});
      }
      v.bounds = head.bounds;
      return head;
    };
    v.add = (m) => addPart(m.meta || {}, m.positions, m.normals, m.uvs, null, null, m.indices, m);
    v.texture = (key, source, wrap) => {
      if (v.lost) return;
      const c = document.createElement("canvas");
      c.width = pot(source.naturalWidth || source.width); c.height = pot(source.naturalHeight || source.height);
      c.getContext("2d").drawImage(source, 0, 0, c.width, c.height);
      const t = v.textures.get(key) || gl.createTexture();
      gl.bindTexture(gl.TEXTURE_2D, t);
      gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, gl.RGBA, gl.UNSIGNED_BYTE, c);
      gl.generateMipmap(gl.TEXTURE_2D);
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.LINEAR_MIPMAP_LINEAR);
      const w = wrap === "clamp" ? gl.CLAMP_TO_EDGE : gl.REPEAT;
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_S, w);
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_T, w);
      v.textures.set(key, t);
      v.redraw();
    };
    v.hide = (pred) => { v.hidden = pred; v.redraw(); };

    // ---- camera ---------------------------------------------------------------------------------------------------
    function orbitEye() {
      const d = v.dist * v.radius, t = v.centre;
      return [t[0] + d * Math.cos(v.pitch) * Math.sin(v.yaw), t[1] + d * Math.sin(v.pitch), t[2] + d * Math.cos(v.pitch) * Math.cos(v.yaw)];
    }
    const forward = () => [-Math.cos(v.pitch) * Math.sin(v.yaw), -Math.sin(v.pitch), -Math.cos(v.pitch) * Math.cos(v.yaw)];
    function camera() {
      if (v.mode === "fly") { const f = forward(); return { e: v.eye, t: [v.eye[0] + f[0], v.eye[1] + f[1], v.eye[2] + f[2]] }; }
      return { e: orbitEye(), t: v.centre };
    }
    v.frame = (lo, hi, opt = {}) => {
      v.centre = opt.centre || [(lo[0] + hi[0]) / 2, (lo[1] + hi[1]) / 2, (lo[2] + hi[2]) / 2];
      v.radius = Math.max(opt.radius || Math.hypot(hi[0] - lo[0], hi[1] - lo[1], hi[2] - lo[2]) / 2, 1e-3);
      v.start = { centre: v.centre.slice(), radius: v.radius, yaw: opt.yaw ?? 0.6, pitch: opt.pitch ?? 0.3, dist: opt.dist ?? 2.6 };
      v.reset();
    };
    v.reset = () => {
      if (!v.start) return;
      Object.assign(v, { centre: v.start.centre.slice(), radius: v.start.radius, yaw: v.start.yaw, pitch: v.start.pitch, dist: v.start.dist });
      v.eye = orbitEye();
      v.redraw();
    };
    v.turnTo = (yaw, pitch, dist) => { v.yaw = yaw; v.pitch = pitch; if (dist) v.dist = dist; v.eye = orbitEye(); v.redraw(); };
    v.setMode = (mode) => {
      if (mode === v.mode) return;
      if (mode === "fly") { v.eye = orbitEye(); } else {
        // orbit round the point in front of where we stand
        const f = forward(), d = v.dist * v.radius;
        v.centre = [v.eye[0] + f[0] * d, v.eye[1] + f[1] * d, v.eye[2] + f[2] * d];
      }
      v.mode = mode;
      v.redraw();
    };

    function matrices(w, h) {
      const { e, t } = camera();
      const near = v.mode === "fly" ? Math.max(v.radius * 0.0004, 0.05) : Math.max(v.radius * v.dist * 0.01, 1e-3);
      const far = v.mode === "fly" ? v.radius * 30 : v.radius * v.dist * 4 + v.radius * 4;
      return { e, mvp: mul(perspective(0.8, w / h, near, far), lookAt(e, t, [0, 1, 0])) };
    }

    function bind(loc, p) {
      const at = (a, b, k) => { if (loc[a] < 0) return; if (!b) { gl.disableVertexAttribArray(loc[a]); gl.vertexAttrib4f(loc[a], -9, -9, 0, 1); return; }
        gl.bindBuffer(gl.ARRAY_BUFFER, b); gl.enableVertexAttribArray(loc[a]); gl.vertexAttribPointer(loc[a], k, gl.FLOAT, false, 0, 0); };
      at("aPos", p.pos, 3); at("aNrm", p.nrm, 3); at("aUv", p.uv, 2); at("aUv2", p.uv2, 2); at("aUv3", p.uv3, 2);
      gl.bindBuffer(gl.ELEMENT_ARRAY_BUFFER, p.idx);
    }
    const tex = (key) => (key ? v.textures.get(key) : null);

    function draw() {
      v.pending = false;
      const scale = window.devicePixelRatio || 1;
      const w = Math.max(1, Math.round(canvas.clientWidth * scale)), h = Math.max(1, Math.round(canvas.clientHeight * scale));
      if (canvas.width !== w || canvas.height !== h) { canvas.width = w; canvas.height = h; }
      gl.viewport(0, 0, w, h);
      gl.clearColor(...v.clear, 1);
      gl.clear(gl.COLOR_BUFFER_BIT | gl.DEPTH_BUFFER_BIT);
      if (!v.parts.length) return;
      gl.enable(gl.DEPTH_TEST);
      gl.useProgram(main.p);
      const { e, mvp } = matrices(w, h);
      gl.uniformMatrix4fv(main.uMvp, false, new Float32Array(mvp));
      gl.uniform3fv(main.uEye, e);
      gl.uniform1i(main.uTex, 0); gl.uniform1i(main.uL1, 1); gl.uniform1i(main.uL2, 2);
      for (const p of v.parts) {
        if (!p.count || v.hidden(p)) continue;
        bind(main, p);
        const t = tex(p.texture);
        gl.activeTexture(gl.TEXTURE0); gl.bindTexture(gl.TEXTURE_2D, t);
        gl.uniform1f(main.uHasTex, t ? 1 : 0);
        gl.uniform3fv(main.uTint, p.tint || (t ? [1, 1, 1] : [0.62, 0.64, 0.66]));
        gl.uniform1f(main.uCut, t && p.alphaCut ? p.alphaCut : 0);
        gl.uniform1f(main.uPick, v.selected === p.index ? 1 : 0);
        const layers = p.layers || [];
        const l1 = layers.find((l) => l.uv === 2), l2 = layers.find((l) => l.uv === 3);
        for (const [l, unit, has, rect] of [[l1, 1, main.uHasL1, main.uR1], [l2, 2, main.uHasL2, main.uR2]]) {
          const lt = l ? tex(l.texture) : null;
          gl.activeTexture(gl.TEXTURE0 + unit); gl.bindTexture(gl.TEXTURE_2D, lt);
          gl.uniform1f(has, lt ? 1 : 0);
          gl.uniform4fv(rect, l ? l.rect : [0, 0, 1, 1]);
        }
        gl.drawElements(gl.TRIANGLES, p.count, p.wide && ext ? gl.UNSIGNED_INT : gl.UNSIGNED_SHORT, 0);
      }
      gl.activeTexture(gl.TEXTURE0);
    }
    v.redraw = () => { if (!v.pending && !v.lost) { v.pending = true; requestAnimationFrame(draw); } };
    v.drawNow = draw;

    v.pickAt = (x, y) => {
      const w = canvas.width, h = canvas.height;
      const fb = gl.createFramebuffer(), rb = gl.createRenderbuffer(), ct = gl.createTexture();
      gl.bindTexture(gl.TEXTURE_2D, ct);
      gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, w, h, 0, gl.RGBA, gl.UNSIGNED_BYTE, null);
      gl.bindRenderbuffer(gl.RENDERBUFFER, rb);
      gl.renderbufferStorage(gl.RENDERBUFFER, gl.DEPTH_COMPONENT16, w, h);
      gl.bindFramebuffer(gl.FRAMEBUFFER, fb);
      gl.framebufferTexture2D(gl.FRAMEBUFFER, gl.COLOR_ATTACHMENT0, gl.TEXTURE_2D, ct, 0);
      gl.framebufferRenderbuffer(gl.FRAMEBUFFER, gl.DEPTH_ATTACHMENT, gl.RENDERBUFFER, rb);
      gl.viewport(0, 0, w, h);
      gl.clearColor(0, 0, 0, 1);
      gl.clear(gl.COLOR_BUFFER_BIT | gl.DEPTH_BUFFER_BIT);
      gl.enable(gl.DEPTH_TEST);
      gl.useProgram(pick.p);
      gl.uniformMatrix4fv(pick.uMvp, false, new Float32Array(matrices(w, h).mvp));
      gl.uniform1i(pick.uTex, 0);
      for (const p of v.parts) {
        if (!p.count || v.hidden(p)) continue;
        bind(pick, p);
        const id = p.index + 1;
        gl.uniform3fv(pick.uId, [(id & 255) / 255, ((id >> 8) & 255) / 255, ((id >> 16) & 255) / 255]);
        const t = tex(p.texture);
        gl.activeTexture(gl.TEXTURE0); gl.bindTexture(gl.TEXTURE_2D, t);
        gl.uniform1f(pick.uCut, t && p.alphaCut ? p.alphaCut : 0);
        gl.drawElements(gl.TRIANGLES, p.count, p.wide && ext ? gl.UNSIGNED_INT : gl.UNSIGNED_SHORT, 0);
      }
      const px = new Uint8Array(4);
      const s = w / Math.max(1, canvas.clientWidth);
      gl.readPixels(Math.round(x * s), Math.round(h - 1 - y * s), 1, 1, gl.RGBA, gl.UNSIGNED_BYTE, px);
      gl.bindFramebuffer(gl.FRAMEBUFFER, null);
      gl.deleteFramebuffer(fb); gl.deleteRenderbuffer(rb); gl.deleteTexture(ct);
      v.redraw();
      return px[0] + (px[1] << 8) + (px[2] << 16) - 1;
    };

    v.save = (name) => {
      draw();
      canvas.toBlob((blob) => {
        if (!blob) { if (window.toast) toast("The picture could not be made.", true); return; }
        const a = document.createElement("a");
        a.href = URL.createObjectURL(blob);
        a.download = `${name}.png`;
        document.body.append(a);
        a.click();
        setTimeout(() => { URL.revokeObjectURL(a.href); a.remove(); }, 2000);
      }, "image/png");
    };

    // ---- input ----------------------------------------------------------------------------------------------------
    let drag = null;
    canvas.tabIndex = 0;
    canvas.addEventListener("contextmenu", (ev) => ev.preventDefault());
    canvas.addEventListener("pointerdown", (ev) => {
      canvas.focus();
      drag = { x: ev.clientX, y: ev.clientY, moved: 0, pan: ev.button === 2 || ev.shiftKey };
      canvas.setPointerCapture(ev.pointerId);
    });
    canvas.addEventListener("pointermove", (ev) => {
      if (!drag) return;
      const dx = ev.clientX - drag.x, dy = ev.clientY - drag.y;
      drag.x = ev.clientX; drag.y = ev.clientY;
      drag.moved += Math.abs(dx) + Math.abs(dy);
      if (drag.pan && v.mode === "orbit") {
        const s = v.radius * v.dist * 0.0022;
        const right = [Math.cos(v.yaw), 0, -Math.sin(v.yaw)];
        const up = [-Math.sin(v.pitch) * Math.sin(v.yaw), Math.cos(v.pitch), -Math.sin(v.pitch) * Math.cos(v.yaw)];
        for (let k = 0; k < 3; k++) v.centre[k] += (-dx * right[k] + dy * up[k]) * s;
      } else if (v.mode === "fly") {
        v.yaw -= dx * 0.005;
        v.pitch = Math.max(-1.5, Math.min(1.5, v.pitch - dy * 0.005));
      } else {
        v.yaw -= dx * 0.01;
        v.pitch = Math.max(-1.5, Math.min(1.5, v.pitch + dy * 0.01));
      }
      v.redraw();
    });
    canvas.addEventListener("pointerup", (ev) => {
      const click = drag && drag.moved < 4 && ev.button === 0;
      drag = null;
      if (click && opts.onPick) {
        const r = canvas.getBoundingClientRect();
        const k = canvas.clientWidth / Math.max(1, r.width || canvas.clientWidth);   // a zoomed page (text size)
        opts.onPick(v.pickAt((ev.clientX - r.left) * k, (ev.clientY - r.top) * k), ev);
      }
    });
    canvas.addEventListener("wheel", (ev) => {
      ev.preventDefault();
      if (v.mode === "fly") { v.speed = Math.max(0.1, Math.min(10, (v.speed || 1) * Math.exp(-ev.deltaY * 0.001))); return; }
      v.dist = Math.max(0.05, Math.min(40, v.dist * Math.exp(ev.deltaY * 0.0012)));
      v.redraw();
    }, { passive: false });
    const KEYS = { KeyW: 1, KeyA: 1, KeyS: 1, KeyD: 1, KeyQ: 1, KeyE: 1, ShiftLeft: 1, ShiftRight: 1 };
    canvas.addEventListener("keydown", (ev) => {
      if (!KEYS[ev.code] || v.mode !== "fly") return;
      ev.preventDefault();
      if (!v.keys.size) requestAnimationFrame(step);
      v.keys.add(ev.code);
    });
    canvas.addEventListener("keyup", (ev) => v.keys.delete(ev.code));
    canvas.addEventListener("blur", () => v.keys.clear());
    let last = 0;
    function step(t) {
      if (!v.keys.size || v.mode !== "fly") { last = 0; return; }
      const dt = last ? Math.min(0.1, (t - last) / 1000) : 1 / 60;
      last = t;
      const k = v.keys;
      const speed = (k.has("ShiftLeft") || k.has("ShiftRight") ? 4 : 1) * (v.speed || 1) * Math.max(30, v.radius * 0.15) * dt;
      const f = [-Math.sin(v.yaw), 0, -Math.cos(v.yaw)], r = [Math.cos(v.yaw), 0, -Math.sin(v.yaw)];
      const go = (dir, s) => { for (let i = 0; i < 3; i++) v.eye[i] += dir[i] * s; };
      if (k.has("KeyW")) go(f, speed);
      if (k.has("KeyS")) go(f, -speed);
      if (k.has("KeyD")) go(r, speed);
      if (k.has("KeyA")) go(r, -speed);
      if (k.has("KeyE")) v.eye[1] += speed;
      if (k.has("KeyQ")) v.eye[1] -= speed;
      draw();
      requestAnimationFrame(step);
    }
    new ResizeObserver(() => v.redraw()).observe(canvas);
    return v;
  }
  return { create };
})();
