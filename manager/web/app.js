"use strict";
/* Mod Manager page: one state poll, five screens (home, mods, code mods, builds, settings), and an
 * action bar with the status line and Play on every screen. */

// ---- core ---------------------------------------------------------------------------
const BUSY = new Set(["applying", "building", "starting", "running", "downloading", "removing"]);
const SCREENS = ["home", "mods", "code", "builds", "settings"];
let state = null;          // last GET /api/state
let pollTimer = null;
let closing = false;       // the UPDATING screen is up: the manager is going away, so nothing polls it any more
let reloadWhenBack = false;   // the manager went away during its own update: the next one brings its own page
let screen = "home";

const $ = (id) => document.getElementById(id);

// ---- looks: text size and animations (SETTINGS; kept in settings.json) ------------------
const TEXT_ZOOM = { small: 0.9, normal: 1, large: 1.15, xlarge: 1.3 };
/** The page's zoom: sizes read from the layout (getBoundingClientRect) are in zoomed pixels. */
const zoomNow = () => parseFloat(document.documentElement.style.zoom) || 1;
/** Text size zooms the whole page (every size stays in proportion); animations off stops them and the smoke. */
function applyLooks(s) {
  if (!s) return;
  document.documentElement.style.zoom = String(TEXT_ZOOM[s.text_size] || 1);
  document.documentElement.classList.toggle("still", s.animations === false);
  document.documentElement.classList.toggle("plain", s.plain_background === true);
  window.dispatchEvent(new Event("motionchange"));
}

/** fetch helper: every POST is JSON (the server refuses anything else). */
async function api(path, body) {
  const opts = body === undefined ? {} : {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  };
  let resp;
  try {
    resp = await fetch(path, opts);
  } catch (err) {
    return { ok: false, status: 0, data: { error: "The manager is not answering." } };
  }
  let data = null;
  try { data = await resp.json(); } catch (err) { data = {}; }
  return { ok: resp.ok, status: resp.status, data: data || {} };
}

/** h("div", {class: "x", onclick: f}, child, "text", ...) */
function h(tag, attrs, ...children) {
  const el = document.createElement(tag);
  for (const [key, value] of Object.entries(attrs || {})) {
    if (value === null || value === undefined || value === false) continue;
    if (key.startsWith("on")) el.addEventListener(key.slice(2), value);
    else if (key === "style" && typeof value === "object") Object.assign(el.style, value);
    else el.setAttribute(key, value === true ? "" : value);
  }
  for (const child of children.flat()) {
    if (child === null || child === undefined || child === false) continue;
    el.append(child instanceof Node ? child : document.createTextNode(String(child)));
  }
  return el;
}

/** Replace a container's children, keeping keyboard focus on the same data-key. */
function replaceKeyed(container, nodes) {
  const key = document.activeElement && container.contains(document.activeElement)
    ? document.activeElement.dataset.key : null;
  container.replaceChildren(...nodes.filter((n) => n !== null && n !== undefined));   // a left-out part is null
  if (key) {
    const again = container.querySelector(`[data-key="${CSS.escape(key)}"]`);
    if (again) again.focus();
  }
}

let toastTimer = null;
function toast(text, bad) {
  const el = $("toast");
  el.textContent = text;
  el.className = "toast" + (bad ? " bad" : "");
  el.hidden = false;
  clearTimeout(toastTimer);
  // a refusal that explains itself stays long enough to read (about 25 characters a second), up to 20 s
  toastTimer = setTimeout(() => { el.hidden = true; }, bad ? Math.min(20000, Math.max(7000, String(text).length * 40)) : 3500);
}

// A mod's picture: the server's art_url (its own image file, /modart/<id>, or game art, /art/<NAME>);
// an older server sends only the game art name.
const artSrc = (mod) => {
  const url = mod && mod.art_url;
  // a mod id is its folder name, sent percent-encoded ("My Pack (2)" -> My%20Pack%20%282%29)
  if (typeof url === "string" && /^\/(art|modart)\/[A-Za-z0-9_.~%\-]+$/.test(url)) return url;
  const name = mod && mod.art;
  return name && /^[A-Z0-9_]+$/.test(name) ? `/art/${name}` : null;
};
const artUrl = (mod) => { const src = artSrc(mod); return src ? `url('${src}')` : "none"; };
/** A mod with no art gets its initials on the tile instead ("My Pitcher: Batter's Side" -> "MP", "Perks++" -> "P++"). */
const initialsOf = (mod) => {
  const words = String(mod.name).match(/[A-Za-z0-9]+/g) || ["?"];
  return words.slice(0, 2).map((w) => w[0].toUpperCase()).join("") + ((/\++$/.exec(mod.name) || [""])[0]);
};
const isBusy = () => !!state && BUSY.has(state.session.status);
/** [[branch, {head, files, mod}]] the last build left out (switched-off mods whose branch would not merge). */
const leftOut = () => Object.entries((state && state.build && state.build.left_out) || {});
const leftOutMods = (v) => (v && (v.mods || (v.mod ? [v.mod] : []))) || [];
const leftOutOf = (modId) => leftOut().find(([, v]) => leftOutMods(v).includes(modId));
/** Why a branch was left out, in a few words. */
function leftOutWhy(v) {
  if (v && v.files && v.files.length) return "conflicts in " + v.files.join(", ");
  if (v && v.reason === "branch not found") return "was not found";
  return "did not merge" + (v && v.reason ? " (" + v.reason + ")" : "");
}
const modNameOf = (id) => ((state.mods || []).find((m) => m.id === id) || {}).name || id;
const gamesText = (games) => games.map((g) => `PID ${g.pid}${g.exe ? ` (${g.exe})` : ""}`).join(", ");

async function poll() {
  clearTimeout(pollTimer);
  const res = await api("/api/state");
  if (closing) return;
  if (res.ok) {
    if (reloadWhenBack) { location.reload(); return; }
    state = res.data;
    if (state.update_all && state.update_all.restarting) { showUpdating(); return; }
    render();
  } else {
    if (res.status === 0 && updatingManager()) reloadWhenBack = true;
    showStateError(res.status === 0 ? "The manager is not answering."
      : res.data.error || `Manager error ${res.status}`);
  }
  pollTimer = setTimeout(poll, !res.ok ? 2000 : isBusy() ? 1000 : 5000);
}

/** /api/state failed: say why, and never leave a stale "Ready" Play clickable. */
function showStateError(text) {
  setStatus(text, "error");
  $("progress").hidden = true;
  const btn = $("play");
  if (document.activeElement === btn) playHadFocus = true;
  btn.disabled = true;
  btn.classList.remove("ready", "busy");
  $("play-label").textContent = "PLAY";
  btn.title = "The manager cannot read its state: " + text;
  $("play-reason").textContent = btn.title;
  $("play-reason").title = btn.title;
}

function render() {
  watchSession();
  renderHome();
  renderExtras();
  renderPlay();
  renderStatus();
  if (screen === "mods") renderLibrary();
  if (screen === "code") { renderCode(); loadCode(); }
  if (screen === "builds") renderBuilds();
  if (screen === "settings") renderSettingsSide();
  $("hero-profile").textContent = state.profile ? "PROFILE · " + baseName(state.profile) : "";
  $("hero-profile").hidden = !state.profile;
  $("hero-profile").title = state.profile ? "Plays on " + state.profile : "";
}

const baseName = (p) => String(p).split(/[\\/]/).filter(Boolean).pop() || p;

// ---- router + keyboard -------------------------------------------------------------
function route() {
  const want = location.hash.replace("#", "");
  const was = screen;
  screen = SCREENS.includes(want) ? want : "home";
  if (screen !== was) $("main").scrollTop = 0;
  for (const name of SCREENS) $("screen-" + name).hidden = name !== screen;
  for (const pill of document.querySelectorAll("#nav .pill")) {
    pill.classList.toggle("active", pill.dataset.screen === screen);
  }
  if (screen === "settings") loadSettings();
  if (screen === "builds") pollLog(true); else stopLog();
  if (state) render();
}

/** Focusable things on the visible screen (+ the nav), for arrow-key movement. */
function focusables() {
  const root = $("screen-" + screen);
  // the mod list is one stop (its focused row); Up/Down inside it are handled by rowKey
  const sel = "button:not(:disabled):not([tabindex='-1']), a.pill, input:not(:disabled), pre.log, .mod-row[tabindex='0']";
  return [...document.querySelectorAll("#nav .pill"), ...root.querySelectorAll(sel),
    ...document.querySelectorAll(".actionbar .status-text[tabindex], .actionbar button:not(:disabled)")]
    .filter((el) => el.offsetParent !== null);
}

function moveFocus(dir) {
  const items = focusables();
  const cur = document.activeElement;
  if (!items.includes(cur)) {
    (items.find((el) => el.classList.contains("mod-row")) || items[0])?.focus();
    return;
  }
  const a = cur.getBoundingClientRect();
  const ax = a.left + a.width / 2, ay = a.top + a.height / 2;
  let best = null, bestScore = Infinity;
  for (const el of items) {
    if (el === cur) continue;
    const b = el.getBoundingClientRect();
    const dx = b.left + b.width / 2 - ax, dy = b.top + b.height / 2 - ay;
    const main = { left: -dx, right: dx, up: -dy, down: dy }[dir];
    if (main <= 4) continue;
    const cross = dir === "left" || dir === "right" ? Math.abs(dy) : Math.abs(dx);
    const score = main + cross * 2;
    if (score < bestScore) { bestScore = score; best = el; }
  }
  if (best) best.focus();
}

document.addEventListener("keydown", (ev) => {
  if (modalClose) {   // a dialog is open: Escape closes it, and the keys do not move focus behind it
    if (ev.key === "Escape") { ev.preventDefault(); modalClose(); }
    return;
  }
  const typing = ev.target.matches("input[type=text], input[type=number], input[type=search], textarea");
  if (ev.key === "Escape") {
    if (typing) ev.target.blur();   // first Escape leaves the field (keeps unsaved edits)
    else location.hash = "#home";
    return;
  }
  if (typing || ev.altKey || ev.ctrlKey || ev.metaKey) return;
  const dir = { ArrowLeft: "left", ArrowRight: "right", ArrowUp: "up", ArrowDown: "down" }[ev.key];
  if (dir && !(ev.target.matches("pre.log, .status-text") && (dir === "up" || dir === "down"))) {
    ev.preventDefault();
    moveFocus(dir);
  }
});

window.addEventListener("hashchange", route);
$("refresh").addEventListener("click", () => location.reload());   // the F5 key, for keyboards without one

for (const btn of document.querySelectorAll("[data-open]")) {
  btn.addEventListener("click", () => openFolder(btn.dataset.open));
}

async function openFolder(what) {
  const res = await api("/api/open", { what });
  if (!res.ok) toast(res.data.error || "Cannot open that folder.", true);
}

// ---- HOME: the mod list (left) and the focused mod's card (right) --------------------
const FOCUS_KEY = "modmanager.focus";
let focusId = null;        // the mod shown in the detail card; kept across polls
try { focusId = localStorage.getItem(FOCUS_KEY); } catch (err) { focusId = null; }
let recheckBusy = false;   // RE-CHECK INSTALLED is running

const rowOf = (id) => $("mod-list").querySelector(`[data-key="${CSS.escape("row:" + id)}"]`);

/** Show mod `id` in the detail card; `moveDom` also moves keyboard focus to its row. */
function setFocus(id, moveDom) {
  focusId = id;
  try { localStorage.setItem(FOCUS_KEY, id); } catch (err) { /* storage blocked: memory only */ }
  if (state) renderHome();
  if (moveDom) {
    const row = rowOf(id);
    if (row) { row.focus(); row.scrollIntoView({ block: "nearest" }); }
  }
}

async function toggleMod(mod) {
  if (mod.code_cant_run) { toast(CodeView.CANT_RUN_MOD, true); return; }   // no switch: it would do nothing
  if (isBusy()) { toast("Wait for the current Play to finish before changing mods.", true); return; }
  const res = await api("/api/select", { id: mod.id, on: !mod.on });
  if (!res.ok) toast(res.data.error || "Could not change the selection.", true);
  poll();
}

/** Chip labels of a mod's parts, by the part names a release's list uses. */
const PART_LABELS = { files: "GAME FILES", runtime: "CODE", patches: "CODE PATCHES", server: "SERVER",
  profile: "OWN PROFILE" };
/** The parts a mod has, as chip labels. */
function partsOf(mod) {
  return [["files", mod.has_files], ["runtime", mod.has_runtime], ["patches", mod.has_patches],
    ["server", mod.has_server], ["profile", mod.own_profile]].filter(([, has]) => has).map(([p]) => PART_LABELS[p]);
}

/** A game-file pack part-way between on and off (status_note): [badge, what is in the game, what Play does when on]. */
const STATUS_NOTES = {
  older: ["OLDER VERSION", "an older version of it is in the game", "the next Play updates it"],
  partly: ["PARTLY INSTALLED", "only part of it is in the game", "the next Play finishes it"],
};
/** [badge, sentence] for a pack part-way, else null. */
function packNote(mod) {
  const note = STATUS_NOTES[mod.status_note];
  if (!note) return null;
  return [note[0], note[1] + " — " + (mod.on ? note[2] : "the next Play takes it out")];
}

/** The install tag of a mod with game files, by whether it is on and whether its files are in the game: a mod that
 *  is on but not in the game yet waits for the next Play (it is not broken); an off mod whose files are still in
 *  comes out at the next Play; an off mod that is out needs no tag. [text, kind, why] or null. */
function installBadge(on, installed) {
  if (on && installed) return ["INSTALLED ✓", "ok", "Its game files are in the game."];
  if (on) return ["ADDED AT NEXT PLAY", "", "Its game files go into the game when you press PLAY."];
  if (installed) return ["REMOVED AT NEXT PLAY", "warn", "It is off: the next Play puts the game's own files back."];
  return null;
}

/** Small state badges for a list row: [[text, kind, why]]. */
function badgesOf(mod) {
  const out = [];
  if (mod.has_files) {
    if (mod.redo) out.push(["INTERRUPTED", "warn", "The last Play stopped half-way: the next Play redoes it."]);
    else if (packNote(mod)) out.push([packNote(mod)[0], "warn", packNote(mod)[1]]);
    else if (mod.status_error) out.push(["STATUS CHECK FAILED", "warn", mod.status_error]);
    else if (mod.installed !== null && mod.installed !== undefined) {
      const tag = installBadge(mod.on, mod.installed);
      if (tag) out.push(tag);
    }
  }
  const lo = leftOutOf(mod.id);
  if (lo) out.push(["LEFT OUT ⚠", "warn", "Left out of the last build: its branch " + leftOutWhy(lo[1])]);
  return out;
}

/** A list row's square picture, or the mod's initials when it has none. */
function thumbFor(mod) {
  return artUrl(mod) === "none"
    ? h("div", { class: "row-thumb initials", "aria-hidden": "true" }, h("span", {}, initialsOf(mod)))
    : h("div", { class: "row-thumb", style: { backgroundImage: artUrl(mod) } });
}

function rowFor(mod, focused) {
  const sw = h("button", {
    class: "switch" + (mod.on ? " on" : ""), type: "button", tabindex: "-1", role: "switch",
    "aria-checked": mod.on ? "true" : "false", "aria-label": (mod.on ? "Switch off " : "Switch on ") + mod.name,
    title: mod.on ? "On: click to switch it off" : "Off: click to switch it on",
    onmousedown: (ev) => ev.preventDefault(),   // a click toggles; it does not take focus
    onclick: (ev) => { ev.stopPropagation(); toggleMod(mod); },
  }, h("span", { class: "switch-text" }, mod.on ? "ON" : "OFF"), h("span", { class: "switch-knob" }));
  return h("div", {
    class: "mod-row" + (mod.on && !mod.code_cant_run ? " on" : "") + (focused ? " focused" : ""),
    role: "option", "aria-selected": focused ? "true" : "false", tabindex: focused ? "0" : "-1",
    "data-key": "row:" + mod.id,
    onclick: () => setFocus(mod.id, true),
    onkeydown: (ev) => rowKey(ev, mod),
  },
  thumbFor(mod),
  h("div", { class: "row-main" },
    h("div", { class: "row-name" }, mod.name),
    mod.code_cant_run ? h("div", { class: "row-desc" }, CodeView.CANT_RUN_MOD)
      : h("div", { class: "row-desc", title: mod.description || null }, mod.description || ""),
    h("div", { class: "row-parts" },
      badgesOf(mod).map(([text, kind, why]) => h("span", { class: "badge-s " + kind, title: why || null }, text)),
      partsOf(mod).map((p) => h("span", { class: "part" }, p)))),
  mod.code_cant_run ? null : sw);
}

/** Up/Down (Home/End) move between rows; Space/Enter switch the focused row on or off. */
function rowKey(ev, mod) {
  if (ev.altKey || ev.ctrlKey || ev.metaKey) return;
  if (ev.key === " " || ev.key === "Enter") {
    ev.preventDefault();
    if (!ev.repeat) toggleMod(mod);
    return;
  }
  const ids = state.mods.map((m) => m.id);
  const at = ids.indexOf(mod.id);
  const to = { ArrowUp: at - 1, ArrowDown: at + 1, Home: 0, End: ids.length - 1 }[ev.key];
  if (to === undefined) return;
  ev.preventDefault();
  ev.stopPropagation();
  if (to >= 0 && to < ids.length && to !== at) setFocus(ids[to], true);
}

function installedText(mod) {
  if (!mod.has_files) return ["no game files", ""];
  if (mod.redo) return ["interrupted — the next Play redoes it", "warn"];
  if (packNote(mod)) return [packNote(mod)[1], "warn"];
  if (mod.status_error) return ["unknown — status check failed", "warn", mod.status_error];
  if (mod.installed === null) return ["checking…", ""];
  if (mod.installed) return mod.on ? ["installed (modded files)", "ok"]
    : ["installed (modded files) — the next Play restores the originals", "warn"];
  return ["original files" + (mod.on ? " — the next Play installs the mod" : ""), ""];
}

/** The code patch sets of one mod (from the build state), [] when unknown. */
const patchSetsOf = (modId) => ((state.build && state.build.patch_sets) || []).filter((p) => p.mod === modId);

/** The code line: [children, kind]. Whether the mod's branch is in the current exe. */
function codeLine(mod) {
  const b = state.build;
  const br = mod.branch;
  if (!br) return [["turns a game feature on or off; nothing to build"], ""];
  const name = [h("code", {}, br), " · "];
  const lo = leftOutOf(mod.id);
  if (lo) return [[...name, "left out of the current exe: its branch " + leftOutWhy(lo[1])], "warn"];
  if (!b || b.error) return [[...name, "build state unknown" + (b && b.error ? ": " + b.error : "")], "warn"];
  const built = b.built_from || {}, needed = b.needed || {};
  if (!b.exe || !br || !(br in built)) return [[...name, "not built yet — Play builds it"], ""];
  if (built[br] !== needed[br]) return [[...name, "changed since the last build — Play rebuilds"], "warn"];
  return [[...name, "in the current exe" + (mod.on ? "" : ", switched off while the mod is off")], "ok"];
}

/** The code patches line: every set with its switch, and whether the exe has the patch text. */
function patchLine(mod) {
  const sets = patchSetsOf(mod.id);
  const b = state.build || {};
  const stale = b.exe && b.built_from && b.needed && b.built_from.patches !== b.needed.patches;
  const items = sets.length
    ? sets.map((p) => h("span", { class: "set" }, p.name + " ", h("code", {}, `${p.env}=${mod.on ? 1 : 0}`)))
    : ["no switches"];
  return [[h("span", { class: "sets" }, items),
    stale ? h("span", { class: "dd-note warn" }, "The patch text changed since the build — Play rebuilds.") : null],
  ""];
}

/** Where an own-profile mod's saves go, in plain words; the folder itself is on hover. */
function profileText(mod) {
  return "Plays on its own copy of your profile, so your normal saves stay untouched.";
}
const profileFolder = (mod) => (mod.on && state.profile ? state.profile : "profile-" + mod.id);

/** "What it changes": one line per part, with its real state. */
function changeLines(mod) {
  const lines = [];
  const add = (label, children, kind, title) => lines.push(
    h("dt", {}, label), h("dd", { class: kind || null, title: title || null }, children));
  if (mod.has_files) {
    const [text, kind, why] = installedText(mod);
    add("Game files", [text, why ? h("pre", { class: "why" }, why) : null], kind);
  }
  if (mod.has_runtime) { const [c, k] = codeLine(mod); add("Code", c, k); }
  if (mod.has_patches) { const [c, k] = patchLine(mod); add("Code patches", c, k); }
  if (mod.has_code) add("Code mods", "changes the game's code; switch each of its code mods on or off in CODE MODS");
  if (mod.has_server) add("Server", "starts its own local server for each Play, stopped when the game closes");
  // a mod on the shared profile changes nothing there: no line (it only repeated the profile folder)
  if (mod.own_profile) add("Saves", profileText(mod), "", "Its profile folder: " + profileFolder(mod));
  return lines;
}

/** The note on a mod whose branch the last build left out, else null. */
function leftOutNote(mod) {
  const entry = leftOutOf(mod.id);
  if (!entry) return null;
  return h("p", { class: "mod-note warn" },
    "Left out of the last build: its branch " + leftOutWhy(entry[1]) +
    ". Switching it on rebuilds and shows the error until its branch is fixed.");
}

/** Text with its **bold** runs as <b> nodes (a feature file is text, never HTML). */
function richText(text) {
  return String(text).split(/\*\*(.+?)\*\*/).map((part, i) => (i % 2 ? h("b", {}, part) : part));
}

/** The mod's feature list (its features file, parsed by the manager): titled sections of bullets and notes. */
function featureList(mod) {
  if (!mod.features || !mod.features.length) return null;
  const out = [h("div", { class: "sub-head" }, "Features")];
  for (const section of mod.features) {
    if (section.title) out.push(h("div", { class: "feature-title" }, section.title));
    let list = null;
    for (const block of section.blocks) {
      if (block.para !== undefined) {
        list = null;
        out.push(h("p", { class: "feature-note" }, richText(block.para)));
        continue;
      }
      if (!list) out.push(list = h("ul", { class: "feature-items" }));
      list.append(h("li", {}, richText(block.bullet),
        block.sub.length ? h("ul", {}, block.sub.map((s) => h("li", {}, richText(s)))) : null));
    }
  }
  return h("div", { class: "features" }, out);
}

/* A title card drawn from the mod's card text ("card": a .json file), in the layout of tools/make_title_card.py:
 * every size and position below is that tool's, in pixels of its 1600x900 card, and the CSS turns one such pixel
 * (--u) into a share of the card's width. Text is measured on a canvas at those sizes, as the tool measures it, so a
 * name fits and wraps the same way at every window size. */
const CARD_FOOTER = "MLB The Show 26  |  Fastball 0.2  |  game 1.0.20";
const cardArtSizes = new Map();   // art path -> [width, height], so a redrawn card sizes its art at once
const cardArtFailed = new Set();  // art paths that did not load: their cards are drawn text-only at once
const cardU = (n) => `calc(var(--u) * ${n})`;
/* canvas fonts with the same family lists as the CSS of the parts they measure, so a missing font falls back alike */
const TC_NAME_FONTS = 'Bahnschrift, "Bahnschrift SemiBold Condensed", "Bahnschrift Condensed", "Arial Narrow", sans-serif';
const TC_TAG_FONTS = 'Bahnschrift, "Segoe UI", sans-serif';     // .tc-tagline, .tc-foot: Bahnschrift, var(--body)
const TC_TEXT_FONTS = '"Segoe UI", Bahnschrift, sans-serif';     // .tc-point, .tc-note: "Segoe UI", var(--body)
const nameFont = (size) => `700 ${size}px ${TC_NAME_FONTS}`;     // .tc-name: Bahnschrift, var(--head)
const tagFont = (size) => `600 ${size}px ${TC_TAG_FONTS}`;
const pointFont = (size) => `400 ${size}px ${TC_TEXT_FONTS}`;
let cardCanvas = null;
function textWidth(text, font) {
  cardCanvas = cardCanvas || document.createElement("canvas").getContext("2d");
  cardCanvas.font = font;
  return cardCanvas.measureText(text).width;
}

/** The largest size from `size` down to `floor` (steps of 2) at which `text` is at most `maxw` wide. */
function fitSize(text, fontAt, size, maxw, floor = 20) {
  for (let s = size; s >= floor; s -= 2) if (textWidth(text, fontAt(s)) <= maxw) return s;
  return floor;
}

/** How many lines `text` takes at `font` in `maxw`, broken as the CSS of .tc-name.wrap breaks it (at spaces, and
 *  inside a word only when the word alone is wider than the line). */
function wrappedLines(text, font, maxw) {
  let lines = 1, used = 0;
  const space = textWidth(" ", font);
  for (const word of String(text).split(/\s+/).filter(Boolean)) {
    const w = textWidth(word, font);
    if (used && used + space + w <= maxw) { used += space + w; continue; }
    if (used) { lines += 1; used = 0; }
    if (w <= maxw) { used = w; continue; }
    for (const ch of word) {   // a word wider than the line: broken anywhere
      const c = textWidth(ch, font);
      if (used + c > maxw && used) { lines += 1; used = 0; }
      used += c;
    }
  }
  return lines;
}

const NAME_FLOOR = 40;   // the smallest name size, for a single long word; below it the name wraps
/** The name in capitals as 1 line (from 150 down) or 2 evenly split lines (from 118 down) of [text, trailing + signs],
 * at the largest size that fits `maxw`; a name that fits neither way at 70 (one long word) goes on down to
 * NAME_FLOOR on one line, then wraps, with `count` the lines it takes. */
function cardTitle(name, maxw) {
  const upper = String(name).toUpperCase();
  const plus = (/\++$/.exec(upper) || [""])[0];
  const body = upper.slice(0, upper.length - plus.length);
  const words = body.split(/\s+/).filter(Boolean);
  const widthAt = (size) => (text, tail = "") =>
    textWidth(text, nameFont(size)) + (tail ? 8 + textWidth(tail, nameFont(size)) : 0);
  for (let size = 150; size >= 70; size -= 4) {
    const width = widthAt(size);
    if (width(body, plus) <= maxw) return { size, lines: [[body, plus]] };
    if (size > 118) continue;   // two lines only at a size that leaves room for the rest of the card
    let best = null;
    for (let cut = 1; cut < words.length; cut++) {
      const a = words.slice(0, cut).join(" "), b = words.slice(cut).join(" ");
      const widest = Math.max(width(a), width(b, plus));
      if (width(a) <= maxw && width(b, plus) <= maxw && (!best || widest < best[0])) best = [widest, a, b];
    }
    if (best) return { size, lines: [[best[1], ""], [best[2], plus]] };
  }
  for (let size = 66; size >= NAME_FLOOR; size -= 4) {
    if (widthAt(size)(body, plus) <= maxw) return { size, lines: [[body, plus]] };
  }
  return { size: NAME_FLOOR, lines: [[body, plus]], wrap: true,
    count: wrappedLines(body + (plus ? " " + plus : ""), nameFont(NAME_FLOOR), maxw) };
}

function titleCard(mod, withArt = true) {
  const text = mod.card_text;
  const wanted = withArt ? artSrc(mod) : null;
  const src = wanted && !cardArtFailed.has(wanted) ? wanted : null;
  const x = src ? 790 : 140, maxw = 1600 - x - 60;
  const at = (left, top, style) => ({ left: cardU(left), top: cardU(top), ...style });
  const card = h("div", { class: "title-card" + (src ? "" : " text-only") });
  const parts = [];
  if (src) {
    const art = h("img", {
      class: "tc-art-img", src, alt: "",
      onload: () => { cardArtSizes.set(src, [art.naturalWidth, art.naturalHeight]); sizeArt(); },
      onerror: () => {   // no picture in this install: the text alone, now and on every redraw
        cardArtFailed.add(src);
        card.replaceWith(titleCard(mod, false));
      },
    });
    const sizeArt = () => {   // shrunk to fit 600x600 at its own aspect ratio, never enlarged (the tool's thumbnail)
      const [w, h0] = cardArtSizes.get(src);
      const k = Math.min(1, 600 / w, 600 / h0);
      Object.assign(art.style, { width: cardU(w * k), height: cardU(h0 * k), visibility: "visible" });
    };
    if (cardArtSizes.has(src)) sizeArt();
    parts.push(h("div", { class: "tc-panel" }), h("div", { class: "tc-art" }, art));
  } else {
    parts.push(h("div", { class: "tc-bar" }));
  }

  const title = cardTitle(mod.name, maxw);
  let y = title.lines.length === 1 ? 150 : 100;
  for (const [line, plus] of title.lines) {
    parts.push(h("div", { class: "tc-name" + (title.wrap ? " wrap" : ""),
      style: at(x, y, { fontSize: cardU(title.size), maxWidth: title.wrap ? cardU(maxw) : null }) },
    line, plus ? h("span", { class: "tc-plus", style: { marginLeft: cardU(8) } }, plus) : null));
    y += Math.floor(title.size * 1.02);
  }
  if (title.wrap) y += (title.count - 1) * Math.ceil(title.size * 1.2);   // the lines a wrapped name takes after its first
  y += 20;
  parts.push(h("div", { class: "tc-tagline",
    style: at(x + 4, y, { fontSize: cardU(fitSize(text.tagline, tagFont, 44, maxw)) }) }, text.tagline));
  y += 100;
  for (const [head, rest] of text.highlights) {
    let size = 32;
    while (size > 22 && textWidth(`${head} - ${rest}`, pointFont(size)) + 40 > maxw) size -= 2;
    parts.push(h("div", { class: "tc-dot",
      style: at(x + 4, y + size * 0.45, { width: cardU(12), height: cardU(12) }) }));
    parts.push(h("div", { class: "tc-point", style: at(x + 36, y, { fontSize: cardU(size) }) },
      h("b", {}, head), ` - ${rest}`));
    y += 60;
  }
  if (text.note) {
    parts.push(h("div", { class: "tc-note",
      style: at(x + 4, Math.max(y + 40, 640), { fontSize: cardU(fitSize(text.note, pointFont, 28, maxw)) }) },
    text.note));
  }
  parts.push(h("div", { class: "tc-foot", style: at(x + 4, 800, { fontSize: cardU(28) }) }, CARD_FOOTER));
  card.append(...parts);
  return card;
}

/** The top of the detail card: the mod's title card (a picture, or drawn from its card text), else its art. */
function detailTop(mod) {
  if (mod.card_url) {
    return h("div", { class: "detail-card" },
      h("img", { class: "detail-card-img", src: mod.card_url, alt: mod.name + " title card" }));
  }
  if (mod.card_text) return h("div", { class: "detail-card" }, titleCard(mod));
  return h("div", { class: "detail-art", style: { backgroundImage: artUrl(mod) } },
    artUrl(mod) === "none"
      ? h("div", { class: "detail-initials", "aria-hidden": "true" }, h("span", {}, initialsOf(mod)))
      : h("div", { class: "detail-art-img", style: { backgroundImage: artUrl(mod) } }));
}

/** A mod's version as the page shows it: "v" in front when it starts with a digit ("6" -> "v6"; "beta-3" stays). */
const versionText = (v) => (/^\d/.test(v) ? "v" + v : v);

/** The mod's name in the detail card, with a small version tag after it when it has a version (drawn as text). */
function detailTitle(name, version) {
  return h("h2", { class: "detail-name" }, name,
    version ? h("span", { class: "part detail-version", title: "Version " + version }, versionText(version)) : null);
}

/** "Needs <mod>": the mods that must be on with this one; a warning while one is off. */
function needsNote(mod) {
  const needs = mod.needs || [];
  if (!needs.length) return null;
  const off = needs.filter((n) => !n.on);
  return h("p", { class: "mod-note" + (mod.on && off.length ? " warn" : "") },
    "Needs " + needs.map((n) => n.name).join(" and ") + " switched on.");
}

/** One button per folder the mod's manifest lists ("folders"), e.g. OPEN FACES FOLDER. */
function folderButtons(mod) {
  return (mod.folders || []).map((name) => h("button", { class: "btn ghost", type: "button",
    "data-key": "open:" + mod.id + ":" + name, title: "Opens the mod's " + name + " folder in Explorer.",
    onclick: () => openFolder("mod:" + mod.id + ":" + name) }, "OPEN " + name.toUpperCase() + " FOLDER"));
}

function detailFor(mod) {
  if (!mod) {
    return [h("div", { class: "detail-body" },
      h("h2", { class: "detail-name" }, "NO MODS FOUND"),
      h("p", { class: "detail-desc" }, state.error ||
        "Put a mod folder with a mod.json in the mods folder, then come back here."))];
  }
  return [
    detailTop(mod),
    h("div", { class: "detail-body" },
      h("div", { class: "detail-head" },
        detailTitle(mod.name, mod.version),
        mod.code_cant_run ? h("div", { class: "detail-actions" }, h("span", { class: "lib-reason" }, CodeView.CANT_RUN_MOD))
          : h("div", { class: "detail-actions" },
            h("span", { class: "detail-flag" + (mod.on ? " on" : "") }, mod.on ? "ON" : "OFF"),
            h("button", { class: "btn " + (mod.on ? "ghost" : "mint"), type: "button", "data-key": "toggle:" + mod.id,
              onclick: () => toggleMod(mod) }, mod.on ? "TURN OFF" : "TURN ON"))),
      h("p", { class: "detail-desc" }, mod.description || "No description."),
      needsNote(mod),
      mod.roster_note ? h("p", { class: "mod-note" }, mod.roster_note) : null,
      leftOutNote(mod),
      featureList(mod),
      ...(() => {   // the heading only over something to show
        const lines = changeLines(mod);
        return lines.length ? [h("div", { class: "sub-head" }, "What it changes"), h("dl", { class: "kv changes" }, lines)] : [];
      })(),
      h("div", { class: "row-actions" },
        h("button", { class: "btn ghost", type: "button", "data-key": "open:" + mod.id,
          onclick: () => openFolder("mod:" + mod.id) }, "OPEN FOLDER"),
        ...folderButtons(mod),
        h("button", { class: "btn ghost", type: "button", "data-key": "recheck", disabled: recheckBusy,
          onclick: recheck }, recheckBusy ? "CHECKING …" : "RE-CHECK INSTALLED"))),
  ];
}

let lastListKey = "", lastDetailKey = "";
let homePicking = null;    // whether Home showed the picker at the last render
/** Every place an update shows: UPDATE EVERYTHING's box, SETTINGS' button and the line above the mod list. */
function renderNewer() {
  const at = document.activeElement;
  drawNewer();
  keepFocus(at);
}
/** `at` had the focus. When it is an update button that was just disabled or went away, HOME's box takes the focus (not
 *  STOP, which a second Enter would press); without the box, the screen's own entry in the top row does. */
function keepFocus(at) {
  if (!at || !at.closest("#update-box, #newer, #settings-update, #settings-back")) return;
  if (!at.disabled && !at.closest("[hidden]")) return;
  const box = $("update-box");
  if (box.contains(at) && !box.hidden) box.focus();
  else document.querySelector("#nav .pill.active").focus();
}
/** The line above the mod list when GitHub has a newer release (state.newer_release; drawn as text). */
function drawNewer() {
  const n = state.newer_release, u = state.update || {};
  renderUpdateAll();
  if (state.update_all) { $("newer").hidden = true; return; }   // UPDATE EVERYTHING has the manager's update in it
  const ready = u.ready || null;
  $("newer").hidden = !n && !ready;
  const canUpdate = !!n && !u.cannot && !ready;
  $("newer-update").hidden = !canUpdate;
  $("newer-restart").hidden = !ready;
  $("newer-open").hidden = !n || !!ready;
  const sb = $("settings-update");
  sb.hidden = !canUpdate && !ready;
  sb.textContent = ready ? "RESTART TO UPDATE" : "UPDATE THE MANAGER";
  for (const id of ["newer-update", "newer-restart", "settings-update"]) $(id).disabled = isBusy();
  if (ready) {
    $("newer-text").textContent = `Release ${ready} of the manager is downloaded.`;
    $("newer-text").title = "Restarting puts it in place; your mods, settings and saves stay as they are.";
    return;
  }
  if (!n) return;
  const fastball = UpdateView.version(n.fastball);   // the server compared the full strings
  $("newer-text").textContent = `Release ${n.release} is out` + (n.fastball_changed ? ` and needs Fastball ${fastball}.` : ".");
  $("newer-text").title = u.cannot || "A newer release of the manager: UPDATE THE MANAGER downloads it and puts it in place.";
}
$("newer-open").addEventListener("click", () => openFolder("release-page"));

/** UPDATE THE MANAGER: download the newer release (a job with the status line), then RESTART TO UPDATE. */
async function updateManager() {
  const n = state.newer_release;
  if (!n) return;
  const ok = await confirmDialog(`Download release ${n.release} of the manager? When it is downloaded, RESTART TO UPDATE `
    + "closes the manager, puts the new release in place and opens it again. Your mods, settings and saves stay as they are.",
  "UPDATE THE MANAGER");
  if (!ok) return;
  const res = await api("/api/update/download", {});
  if (!res.ok) toast(res.data.error || "Cannot update the manager now.", true);
  poll();
}
async function restartToUpdate() {
  const res = await api("/api/update/apply", {});
  if (!res.ok) { toast(res.data.error || "Cannot update the manager now.", true); return; }
  showUpdating();
}
/** The manager is closing to put its new release in place: say so over the whole page, then close the window. */
function showUpdating() {
  closing = true;
  clearTimeout(pollTimer);
  stopLog();
  $("gone-title").textContent = "UPDATING";
  $("gone-text").textContent = "The manager is closing to put the new release in place; it opens again in a moment. "
    + "If it does not open within a few minutes, start it yourself.";
  $("gone").hidden = false;
  setTimeout(() => window.close(), 1500);
}
$("newer-update").addEventListener("click", updateManager);
$("newer-restart").addEventListener("click", restartToUpdate);
$("settings-update").addEventListener("click", () => (state.update_all ? updateEverything()
  : (state.update || {}).ready ? restartToUpdate() : updateManager()));

/** UPDATE EVERYTHING: HOME's box under the game card, and the same button in SETTINGS (state.update_all). */
const updateJob = JobProgress.make("Updating everything");
$("update-text").after(updateJob.el);
const updateRunning = () => !!(state && state.update_all && state.update_all.running);
/** The running update is at the manager's own step. */
function updatingManager() {
  const p = updateRunning() && state.session.progress;
  return !!p && state.update_all.steps[p.step - 1] === "manager";
}
function renderUpdateAll() {
  const u = state.update_all, b = state.go_back, backHere = !!b && !b.hidden;   // hidden: only in SETTINGS
  $("update-box").hidden = !(u || backHere) || !!(state.extras && state.extras.running);   // only the job that runs shows
  $("settings-update-warn").hidden = true;
  const put = (id, text) => { $(id).hidden = !text; if ($(id).textContent !== text) $(id).textContent = text; };
  const older = b ? UpdateView.back(b, state.session) : { text: "", warn: "" };
  put("update-back", backHere ? "GO BACK TO FASTBALL " + b.version : "");
  put("settings-back", b ? "GO BACK TO FASTBALL " + b.version : "");
  put("update-keep", backHere && b.can_keep ? "KEEP FASTBALL " + b.have : "");
  $("update-keep").title = "Hides this until you switch on a mod that changes the game's code; the button to go back stays in SETTINGS.";
  for (const id of ["update-back", "settings-back"]) $(id).disabled = isBusy();
  if (!u) {
    updateJob.el.hidden = true;
    for (const id of ["update-go", "update-stop", "update-open"]) $(id).hidden = true;
    put("update-text", older.text);
    put("update-warn", older.warn);
    put("update-note", "");
    put("settings-update-warn", older.warn);
    return;
  }
  const said = UpdateView.line(u, state.newer_release, state.session);
  const go = !u.resume ? "UPDATE EVERYTHING" : u.back ? "FINISH GOING BACK" : "GO ON UPDATING";
  const stop = u.back ? "STOP GOING BACK" : "STOP UPDATING";
  updateJob.el.hidden = !u.running;
  if (u.running) updateJob.update(state.session.progress);
  put("update-text", u.running ? "" : said.text);
  const warn = u.running ? "" : [said.warn, older.warn].filter(Boolean).join(" ");
  put("update-warn", warn);
  put("update-note", u.running && u.stopping ? "Stopping as soon as this can be left; the steps that are finished are kept."
    : backHere ? older.text : "");
  for (const id of ["update-go", "settings-update"]) {
    $(id).textContent = go;
    $(id).disabled = isBusy();
  }
  $("update-go").hidden = u.running;
  $("settings-update").hidden = false;
  put("settings-update-warn", warn);
  $("update-stop").hidden = !u.running && !u.resume;
  $("update-stop").disabled = u.stopping;
  $("update-stop").textContent = u.stopping ? "STOPPING …" : stop;
  $("update-stop").title = u.running ? "Stops this; the steps that are finished are kept."
    : "Forgets this; the steps that are finished are kept.";
  $("update-open").hidden = u.running || !state.newer_release;
}

/** Ask with what will be done, then begin; GO ON UPDATING goes on without asking again. */
async function updateEverything() {
  if (state.update_all.cannot) await poll();   // it may be put right by now
  const u = state.update_all;
  if (closing || !u) return;
  if (u.cannot) { toast(u.cannot, true); return; }
  if (!u.resume && !await askUpdate(UpdateView.question(u.steps, state.newer_release), "UPDATE EVERYTHING")) return;
  const extra = await askedNoBackup();
  if (!extra || closing) return;
  const res = await api("/api/update/all", extra);
  if (!res.ok) toast(res.data.error || "Cannot update everything now.", true);
  poll();
}
/** After an update that stopped because the saves could not be backed up: what the player says to that (support.js), as
 *  what the request adds; null when they cancel. */
const askedNoBackup = async () => state.saves && state.saves.failed.update ? askNoBackup(state.saves.failed.update) : {};
/** The question `q` of UpdateView (question or backQuestion) as a dialog; whether the player said yes. */
const askUpdate = (q, yes) => confirmDialog([h("p", { class: "modal-text" }, q.intro),
  h("ol", { class: "modal-text update-steps" }, q.steps.map(([what, how]) => h("li", {}, h("b", {}, what + "."), " " + how))),
  ...[q.outro, q.saves, q.after].filter(Boolean).map((text) => h("p", { class: "modal-text" }, text))], yes);

/** GO BACK TO FASTBALL (state.go_back): the older Fastball the mods need, in place of a newer one; always asked first. */
async function goBack() {
  if (state.go_back && state.go_back.cannot) await poll();   // it may be put right by now
  const b = state.go_back;
  if (closing || !b) return;
  if (b.cannot) { toast(b.cannot, true); return; }
  if (!await askUpdate(UpdateView.backQuestion(b, state.newer_release, !!state.saves && state.saves.auto), "GO BACK TO FASTBALL " + b.version)) return;
  const extra = await askedNoBackup();
  if (!extra || closing) return;
  const res = await api("/api/update/back", { version: b.version, steps: b.steps, ...extra });
  if (!res.ok) toast(res.data.error || "Cannot go back to an older Fastball now.", true);
  poll();
}
async function keepFastball() {
  const res = await api("/api/update/back/keep", {});
  if (!res.ok) toast(res.data.error || "Cannot save that now.", true);
  poll();
}
async function stopUpdating() {
  const res = await api("/api/update/all/stop", {});
  if (!res.ok) toast(res.data.error || "Cannot stop the update now.", true);
  poll();
}
$("update-go").addEventListener("click", updateEverything);
$("update-stop").addEventListener("click", stopUpdating);
for (const id of ["update-back", "settings-back"]) $(id).addEventListener("click", goBack);
$("update-keep").addEventListener("click", keepFastball);
$("update-open").addEventListener("click", () => openFolder("release-page"));

/** The line above the mod list when the Game folder holds no game (state.game_problem), or a game the mods' code
 *  isn't made for (state.code_problem: another update, a processor without AVX2); drawn as text. */
function renderGameProblem() {
  const p = state.game_problem || state.code_problem;
  $("game-problem").hidden = !p;
  $("game-problem-text").textContent = p || "";
}

/** The lines above the mod list: changes waiting for the next Play, and Mod the Show Manager's marks. */
function renderHomeLines() {
  const n = state.pending_changes || 0;
  $("pending-line").hidden = !(n > 0);
  $("pending-text").textContent = n === 1 ? "1 mod changes the game at the next Play."
    : `${n} mods change the game at the next Play.`;
  $("mtsm-line").hidden = !state.mtsm;
  const m = state.mtsm;
  const changed = !!m && (m.backups > 0 || m.exe_swapped || m.startup_file);
  $("mtsm-text").textContent = changed || !m ? "Mod the Show Manager has changed this game."
    : "You have mods from Mod the Show Manager.";
  $("mtsm-undo").hidden = !!m && !changed;
  for (const id of ["mtsm-bring", "mtsm-undo"]) $(id).disabled = isBusy();
}

/** HOME's game card: the game's files, Fastball, play time and the exe Play starts (state.game_card). */
const playTimeText = (sec) => {
  if (sec === null || sec === undefined) return "Not recorded yet";
  const hours = Math.floor(sec / 3600), mins = Math.floor((sec % 3600) / 60);
  return hours ? `${hours} h ${mins} min` : `${mins} min`;
};
const dayText = (day) => new Date(day + "T00:00:00Z").toLocaleDateString("en-GB",
  { day: "numeric", month: "short", year: "numeric", timeZone: "UTC" });
let lastGameKey = "";
function renderGameCard() {
  const c = state.game_card;
  const shown = !!c && c.files !== "none";
  $("game-card").hidden = !shown;
  if (!shown) return;
  const key = JSON.stringify(c);
  if (key === lastGameKey) return;
  lastGameKey = key;
  const fastball = c.fastball ? String(c.fastball).split("+")[0] : null;
  const modded = c.files === "modded";
  const cells = [
    ["GAME FILES", modded ? (c.modded.length === 1 ? `Changed by ${c.modded[0]}` : `Changed by ${c.modded.length} mods`)
      : "The game's own", modded ? "Mods whose files are in the game now: " + c.modded.join(", ")
      : "No mod has changed the game's files."],
    ["FASTBALL", fastball ? fastball + (c.built ? `, built ${dayText(c.built)}` : "") : "Not recorded",
      fastball ? `Fastball ${c.fastball} made this game` + (c.built ? ` on ${dayText(c.built)}.` : ".")
        : "The game folder has no record of the Fastball setup that installed it."],
    ["PLAY TIME", playTimeText(c.play_seconds), "Time played in the profile Play uses: " + c.profile],
    ["PLAY STARTS", c.combined ? "The manager's build" : "The game's own mlb.exe", c.exe],
  ];
  $("game-card").replaceChildren(...cells.map(([label, value, title]) => h("div", { class: "gc-cell", title },
    h("div", { class: "gc-k" }, label), h("div", { class: "gc-v" }, value))));
}

/** What you do on each screen: the hover hint of its tab in the top bar. */
const SCREEN_HINTS = {
  mods: "Switch mods on and off, put them in order, add one from a zip or make a sample mod.",
  code: "Switch each code mod on or off and turn its dials.",
  rosters: "Change teams and players, and give every player a bat, a head size or new ratings.",
  textures: "Look at the game's pictures and put your own in their place.",
  files: "Look through every game file and put your own copy in a mod.",
  stadiums: "Fly round a ballpark in 3D and change the sign you click.",
  sounds: "Play the game's sounds and swap in your own.",
  music: "Choose the songs players walk up to and relievers come in to, and where each song starts.",
  models: "Look at the game's 3D models and swap or reshape them.",
  scoreboards: "Move, repaint or design the scorebug and the ballpark boards.",
  builds: "See the game the manager built and read the logs.",
  settings: "Folders, the game's display, text size, guides and help.",
};
function renderTabHints() {
  for (const p of document.querySelectorAll("#nav a.pill")) {
    const hint = SCREEN_HINTS[p.dataset.screen];
    if (hint && !p.title) p.title = hint;
  }
}

function renderHome() {
  renderGameCard();
  renderTabHints();
  renderNewer();
  renderGameProblem();
  renderHomeLines();
  const picking = pickerShown();
  const have = (state.mods || []).length > 0;
  const get = $("get-mods");
  get.hidden = picking && !have;   // the picker with no mods yet has nothing to go back to
  get.textContent = picking ? "MY MODS" : "GET MODS";
  get.title = picking ? "Shows the mods you have." : "Shows mods you can add: this release's, and mods other players shared.";
  $("mods-title").textContent = picking ? "GET MODS" : "MODS";
  $("pick-foot").hidden = $("pick-hint").hidden = $("pick-tabs").hidden = !picking;
  $("list-hint").hidden = picking;
  if (picking !== homePicking) {   // the list and the card are drawn afresh when the picker opens or closes
    homePicking = picking;
    lastListKey = lastDetailKey = lastPickKey = lastPickDetailKey = "";
  }
  if (picking) { renderPicker(); return; }
  const mods = state.mods || [];
  if (mods.length && !mods.some((m) => m.id === focusId)) focusId = mods[0].id;
  const counted = mods.filter((m) => !m.code_cant_run);   // a mod whose code mods can't run here has no switch
  const on = counted.filter((m) => m.on).length;
  $("mods-count").textContent = counted.length ? `${on} OF ${counted.length} ON` : "";
  $("mod-list").classList.toggle("busy", isBusy());   // switches wait for the Play to end
  $("mods-error").hidden = !state.error;
  $("mods-error").textContent = state.error || "";
  const b = state.build || {};
  const listKey = JSON.stringify(["list", mods, focusId, b.left_out]);
  if (listKey !== lastListKey) {
    lastListKey = listKey;
    replaceKeyed($("mod-list"), mods.length ? mods.map((m) => rowFor(m, m.id === focusId))
      : [h("div", { class: "list-empty" }, "NO MODS FOUND")]);
  }
  const mod = mods.find((m) => m.id === focusId) || null;
  const detailKey = JSON.stringify(["list", mod, state.profile, state.error, b.error, b.exe, b.built_from, b.needed,
    b.patch_sets, b.left_out, recheckBusy]);
  if (detailKey !== lastDetailKey) {
    lastDetailKey = detailKey;
    replaceKeyed($("detail"), detailFor(mod));
  }
}

async function recheck() {
  recheckBusy = true;
  if (state) renderHome();
  toast("Checking what is installed …");
  const res = await api("/api/state?refresh=1");
  recheckBusy = false;
  if (res.ok) { state = res.data; render(); toast("Installed state checked."); }
  else { if (state) render(); toast(res.data.error || "Could not check what is installed.", true); }
  const again = $("detail").querySelector('[data-key="recheck"]');
  if (again && document.activeElement === document.body) again.focus();
}

// ---- HOME, the picker: this release's mods with tick boxes (player mode: first run, and GET MODS) ----
const pick = {
  open: false,          // GET MODS was pressed (with no mods here yet the picker shows anyway)
  catalog: null,        // last GET /api/catalog: {release, mods: [...]}
  loading: false,
  ticked: new Set(),    // ids to download
  focus: null,          // the mod shown in the detail card
  tab: "release",       // "release": this release's mods; "shared": mods shared by players
};
let statusNote = null;  // a refusal or a failed list: shown in the status line while the picker is open, until
                        // the next action, a Play, download or removal starting or ending, or a settings save
let lastSession = null; // the session status at the last render, to see a download or removal end
let lastUpdating = false;   // UPDATE EVERYTHING was running at the last render

const isPlayer = () => !!state && state.mode === "player";
const pickerShown = () => !!state && (pick.open || (isPlayer() && !(state.mods || []).length));
const pickMods = () => (pick.catalog && pick.catalog.mods) || [];
const sizeText = (bytes) => (bytes < 1e5 ? `${Math.max(1, Math.round(bytes / 1e3))} KB` : `${(bytes / 1e6).toFixed(1)} MB`);

async function loadCatalog() {
  if (pick.loading) return;
  pick.loading = true;
  if (state) renderHome();
  const res = await api("/api/catalog");
  pick.loading = false;
  if (res.ok) {
    pick.catalog = res.data;
    statusNote = null;
    const offered = new Set(pickMods().filter((m) => !m.installed).map((m) => m.id));
    for (const id of [...pick.ticked]) if (!offered.has(id)) pick.ticked.delete(id);
  } else {
    pick.catalog = null;
    statusNote = res.data.error || "Cannot get the list of mods.";
  }
  if (state) render();
}

/** Called on every render: a session that starts or ends clears an old note; a download or removal that just
 *  ended changes what is installed, so the picker's list is fetched again. */
function watchSession() {
  const now = state.session.status, was = lastSession;
  lastSession = now;
  const updated = lastUpdating && !updateRunning();   // its last step is often a build, with newer mods before it
  lastUpdating = updateRunning();
  if (was === null || now === was) return;
  statusNote = null;   // what a refusal or a failed list said may no longer hold
  if ((updated || was === "downloading" || was === "removing") && pickerShown()) loadCatalog();
}

function setPickFocus(id, moveDom) {
  pick.focus = id;
  if (state) renderHome();
  if (moveDom) {
    const row = $("mod-list").querySelector(`[data-key="${CSS.escape("pick:" + id)}"]`);
    if (row) { row.focus(); row.scrollIntoView({ block: "nearest" }); }
  }
}

function toggleTick(m) {
  if (m.installed) return;
  if (isBusy()) { toast("Wait for the current job to finish before changing the selection.", true); return; }
  if (pick.ticked.has(m.id)) pick.ticked.delete(m.id); else pick.ticked.add(m.id);
  renderHome();
}

/** A refused request: its plain reason in the status line (kept until the next action) and a toast. */
function refused(res, fallback) {
  statusNote = res.data.error || fallback;
  renderStatus();
  toast(statusNote, true);
}

async function getMods() {
  const ids = pickMods().filter((m) => pick.ticked.has(m.id) && !m.installed).map((m) => m.id);
  const res = await api("/api/get-mods", { ids });
  if (res.ok) { statusNote = null; pick.ticked.clear(); } else refused(res, "Cannot download mods now.");
  poll();
}

async function removeMod(m) {
  if (isBusy()) { toast("Wait for the current job to finish before removing a mod.", true); return; }
  const res = await api("/api/remove-mod", { id: m.id });
  if (res.ok) statusNote = null; else refused(res, "Cannot remove it now.");
  poll();
}

/** A check mark (drawn, so it sits in the middle of its box at every size). */
function tickMark() {
  const ns = "http://www.w3.org/2000/svg";
  const svg = document.createElementNS(ns, "svg");
  svg.setAttribute("viewBox", "0 0 24 24");
  svg.setAttribute("aria-hidden", "true");
  const path = document.createElementNS(ns, "path");
  path.setAttribute("d", "M5 12.25l4.5 4.5L19 7.25");   // its ink box is centred on (12, 12)
  svg.append(path);
  return svg;
}

/** Badges of a release mod: installed here, and whether this release updates it. */
function pickBadges(m) {
  if (!m.installed) return [];
  const out = [["INSTALLED", "ok", "It is in your mods folder."]];
  if (!m.update) return out;
  // the release tag decides an update; the badge names the versions when both are known and differ
  const from = m.local_version, to = m.own_version;
  if (from && to && from !== to) {
    out.push([`${versionText(from)} → ${versionText(to)}`, "warn",
      `You have ${versionText(from)} (release ${m.installed_release}); downloading updates it to ${versionText(to)}.`]);
  } else {
    out.push(["UPDATE", "warn", `You have release ${m.installed_release}; downloading updates it.`]);
  }
  return out;
}

function pickRowFor(m, focused) {
  const ticked = pick.ticked.has(m.id);
  const quiet = (ev) => ev.preventDefault();   // a click acts; it does not take focus from the row
  const right = m.installed
    ? h("button", { class: "btn ghost small row-remove", type: "button", tabindex: "-1",
      title: "Deletes this mod from your mods folder.", onmousedown: quiet,
      onclick: (ev) => { ev.stopPropagation(); removeMod(m); } }, "REMOVE")
    : h("button", { class: "tick" + (ticked ? " on" : ""), type: "button", tabindex: "-1", role: "checkbox",
      "aria-checked": ticked ? "true" : "false", "aria-label": (ticked ? "Unselect " : "Select ") + m.name,
      title: ticked ? "Selected: click to leave it out" : "Click to select it", onmousedown: quiet,
      onclick: (ev) => { ev.stopPropagation(); toggleTick(m); } }, tickMark());
  return h("div", {
    class: "mod-row pick-row" + (ticked || m.installed ? " on" : "") + (focused ? " focused" : ""),
    role: "option", "aria-selected": focused ? "true" : "false", tabindex: focused ? "0" : "-1",
    "data-key": "pick:" + m.id,
    onclick: () => setPickFocus(m.id, true),
    onkeydown: (ev) => pickKey(ev, m),
  },
  thumbFor(m),
  h("div", { class: "row-main" },
    h("div", { class: "row-name" }, m.name),
    h("div", { class: "row-desc", title: m.description || null }, m.description || ""),
    h("div", { class: "row-parts" },
      pickBadges(m).map(([text, kind, why]) => h("span", { class: "badge-s " + kind, title: why }, text)),
      m.parts.map((p) => h("span", { class: "part" }, PART_LABELS[p])))),
  h("span", { class: "pick-size", title: m.own_version ? "Version and download size" : "Download size" },
    (m.own_version ? versionText(m.own_version) + " · " : "") + sizeText(m.size)),
  right);
}

/** Up/Down (Home/End) move between rows; Space/Enter select or unselect the focused row. */
function pickKey(ev, m) {
  if (ev.altKey || ev.ctrlKey || ev.metaKey) return;
  if (ev.key === " " || ev.key === "Enter") {
    ev.preventDefault();
    if (!ev.repeat) toggleTick(m);
    return;
  }
  const ids = pickMods().map((x) => x.id);
  const at = ids.indexOf(m.id);
  const to = { ArrowUp: at - 1, ArrowDown: at + 1, Home: 0, End: ids.length - 1 }[ev.key];
  if (to === undefined) return;
  ev.preventDefault();
  ev.stopPropagation();
  if (to >= 0 && to < ids.length && to !== at) setPickFocus(ids[to], true);
}

/** The list area while there is no list: getting it, or why it could not be had. */
function pickEmpty() {
  if (pick.loading || (!pick.catalog && !statusNote)) return h("div", { class: "list-empty" }, "GETTING THE LIST OF MODS …");
  if (!pick.catalog) {
    return h("div", { class: "list-empty pick-error" },
      h("p", {}, statusNote),
      h("button", { class: "btn ghost small", type: "button", "data-key": "catalog-again", onclick: loadCatalog }, "TRY AGAIN"));
  }
  return h("div", { class: "list-empty" }, "THIS RELEASE HAS NO MODS");
}

function pickDetailFor(m) {
  if (!m) {
    return [h("div", { class: "detail-body" },
      h("h2", { class: "detail-name" }, "GET MODS"),
      h("p", { class: "detail-desc" }, pick.catalog ? "This release has no mods."
        : "Pick the mods you want from this release's list, then download them."))];
  }
  const ticked = pick.ticked.has(m.id);
  const kv = [h("dt", {}, "Version"), h("dd", {}, m.own_version ? versionText(m.own_version) : m.version || "—"),
    h("dt", {}, "Size"), h("dd", {}, sizeText(m.size)),
    h("dt", {}, "Parts"), h("dd", {}, m.parts.map((p) => PART_LABELS[p].toLowerCase()).join(", ") || "—")];
  if (m.installed) {
    kv.push(h("dt", {}, "You have"), h("dd", { class: m.update ? "warn" : "ok" },
      (m.local_version ? `${versionText(m.local_version)}, ` : "") +
      `release ${m.installed_release}` + (m.update ? " — downloading updates it" : "")));
  }
  return [
    detailTop(m),
    h("div", { class: "detail-body" },
      h("div", { class: "detail-head" },
        detailTitle(m.name, m.own_version),
        h("div", { class: "detail-actions" },
          h("span", { class: "detail-flag" + (ticked || m.installed ? " on" : "") }, m.installed ? "INSTALLED" : sizeText(m.size)),
          m.installed
            ? h("button", { class: "btn ghost", type: "button", "data-key": "remove:" + m.id, disabled: isBusy(),
              title: "Deletes this mod from your mods folder.", onclick: () => removeMod(m) }, "REMOVE")
            : h("button", { class: "btn " + (ticked ? "ghost" : "mint"), type: "button", "data-key": "tick:" + m.id,
              disabled: isBusy(), onclick: () => toggleTick(m) }, ticked ? "UNSELECT" : "SELECT"))),
      h("p", { class: "detail-desc" }, m.description || "No description."),
      featureList(m),
      h("div", { class: "sub-head" }, "Download"),
      h("dl", { class: "kv changes" }, kv)),
  ];
}

/** Give every row's size column ("v7 · 53.2 MB") the width of the widest one, so their right edges and the
 *  descriptions' cut-off points line up down the list (--pick-size-w; unset while there is nothing to measure). */
function fitSizeColumn() {
  const list = $("mod-list");
  list.style.removeProperty("--pick-size-w");   // natural widths first
  const widest = Math.max(0, ...[...list.querySelectorAll(".pick-size")].map((el) => el.getBoundingClientRect().width));
  if (widest > 0) list.style.setProperty("--pick-size-w", widest / zoomNow() + "px");
}

let lastPickKey = "", lastPickDetailKey = "";
function renderPicker() {
  for (const [id, tab] of [["tab-release", "release"], ["tab-shared", "shared"]]) {
    $(id).classList.toggle("active", pick.tab === tab);
    $(id).setAttribute("aria-selected", pick.tab === tab ? "true" : "false");
  }
  $("download").hidden = pick.tab !== "release";
  $("shared-refresh").hidden = pick.tab !== "shared";
  $("pick-hint").replaceChildren("↑ ↓ pick a mod · ", h("b", {}, pick.tab === "shared" ? "Enter" : "Space"),
    pick.tab === "shared" ? " add it" : " / ", ...(pick.tab === "shared" ? [] : [h("b", {}, "Enter"), " select or unselect it"]));
  if (pick.tab === "shared") { renderShared(); return; }
  if (!pick.catalog && !pick.loading && !statusNote) loadCatalog();
  const list = pickMods();
  if (list.length && !list.some((m) => m.id === pick.focus)) pick.focus = list[0].id;
  const offered = list.filter((m) => !m.installed).length;
  const updates = list.some((m) => m.update);
  $("mods-count").textContent = !pick.catalog ? "" : offered ? `${pick.ticked.size} SELECTED` : "ALL INSTALLED";
  $("mod-list").classList.toggle("busy", isBusy());
  $("mods-error").hidden = !state.error;
  $("mods-error").textContent = state.error || "";
  const dl = $("download");
  dl.disabled = isBusy() || !pick.catalog || !(pick.ticked.size || updates);
  $("pick-note").textContent = !pick.catalog ? ""
    : updates ? "Downloads the ticked mods and updates your installed ones to this release."
      : "Downloads the ticked mods from this release.";
  $("pick-note").title = pick.catalog ? "Release " + pick.catalog.release : "";
  const busy = isBusy();
  const listKey = JSON.stringify(["pick", pick.catalog, [...pick.ticked], pick.focus, pick.loading, statusNote, busy]);
  if (listKey !== lastPickKey) {
    lastPickKey = listKey;
    replaceKeyed($("mod-list"), list.length ? list.map((m) => pickRowFor(m, m.id === pick.focus)) : [pickEmpty()]);
  }
  fitSizeColumn();   // every render: the list may have been drawn while Home was hidden (nothing to measure then)
  const mod = list.find((m) => m.id === pick.focus) || null;
  const detailKey = JSON.stringify(["pick", mod, pick.ticked.has(mod && mod.id), pick.catalog && pick.catalog.release, busy]);
  if (detailKey !== lastPickDetailKey) {
    lastPickDetailKey = detailKey;
    replaceKeyed($("detail"), pickDetailFor(mod));
  }
}

$("get-mods").addEventListener("click", () => {
  pick.open = !pickerShown();
  statusNote = null;
  if (pick.open) {   // fresh lists each time it opens
    pick.catalog = null;
    shared.data = null;
    pick.tab = isPlayer() ? "release" : "shared";   // a developer copy has no release to download from
  }
  renderHome();
  renderStatus();
});
function showTab(tab) {
  if (pick.tab === tab) return;
  pick.tab = tab;
  statusNote = null;
  lastPickKey = lastPickDetailKey = "";
  renderHome();
  renderStatus();
}
$("tab-release").addEventListener("click", () => showTab("release"));
$("tab-shared").addEventListener("click", () => showTab("shared"));
$("shared-refresh").addEventListener("click", () => loadShared(true));

// ---- GET MODS, second tab: mods shared by players (our list and Mod the Show Manager's) ----
const shared = {
  data: null,       // last GET /api/shared: {lists: [{key, name, ok, error, mods: [...]}]}
  loading: false,
  focus: null,      // "<list>:<id>" of the mod shown in the detail card
  adding: null,     // the one being added
};
const sharedKey = (m) => m.list + ":" + m.id;
const sharedMods = () => (shared.data ? shared.data.lists.flatMap((l) => l.mods) : []);
const listName = (key) => ((shared.data && shared.data.lists.find((l) => l.key === key)) || {}).name || key;

async function loadShared(refresh) {
  if (shared.loading) return;
  shared.loading = true;
  if (state) renderHome();
  const res = await api("/api/shared" + (refresh ? "?refresh=1" : ""));
  shared.loading = false;
  if (res.ok) { shared.data = res.data; statusNote = null; }
  else { shared.data = null; statusNote = res.data.error || "Cannot get the lists of shared mods."; }
  if (state) render();
}

async function addShared(m) {
  if (m.in_mods || shared.adding) return;
  shared.adding = sharedKey(m);
  renderHome();
  toast(`Adding ${m.name} …`);
  const res = await api("/api/shared/add", { list: m.list, id: m.id });
  shared.adding = null;
  if (res.ok) toast(`Added ${m.name} to your mods, switched off. Switch it on in HOME or MODS.`);
  else refused(res, "Cannot add it now.");
  await loadShared(false);
  poll();
}

function setSharedFocus(key, moveDom) {
  shared.focus = key;
  if (state) renderHome();
  if (moveDom) {
    const row = $("mod-list").querySelector(`[data-key="${CSS.escape("shared:" + key)}"]`);
    if (row) { row.focus(); row.scrollIntoView({ block: "nearest" }); }
  }
}

/** Up/Down (Home/End) move between rows; Space/Enter add the focused one. */
function sharedKeyDown(ev, m) {
  if (ev.altKey || ev.ctrlKey || ev.metaKey) return;
  if (ev.key === "Enter" || ev.key === " ") { ev.preventDefault(); if (!ev.repeat) addShared(m); return; }
  const keys = sharedMods().map(sharedKey);
  const at = keys.indexOf(sharedKey(m));
  const to = { ArrowUp: at - 1, ArrowDown: at + 1, Home: 0, End: keys.length - 1 }[ev.key];
  if (to === undefined) return;
  ev.preventDefault();
  ev.stopPropagation();
  if (to >= 0 && to < keys.length && to !== at) setSharedFocus(keys[to], true);
}

/** Who made it and which list it is on, in one line. */
const madeBy = (m) => (m.author ? `By ${m.author}` : "Maker not named") + ` · from ${listName(m.list)}'s list`;

function sharedRowFor(m, focused) {
  const key = sharedKey(m);
  const quiet = (ev) => ev.preventDefault();
  const right = m.in_mods
    ? h("span", { class: "badge-s ok row-have", title: `It is in your mods as ${m.in_mods}.` }, "IN YOUR MODS")
    : h("button", { class: "btn mint small row-remove", type: "button", tabindex: "-1", onmousedown: quiet,
      disabled: !!shared.adding, title: "Downloads it and adds it to your mods, switched off.",
      onclick: (ev) => { ev.stopPropagation(); addShared(m); } }, shared.adding === key ? "ADDING …" : "ADD");
  return h("div", {
    class: "mod-row pick-row" + (m.in_mods ? " on" : "") + (focused ? " focused" : ""),
    role: "option", "aria-selected": focused ? "true" : "false", tabindex: focused ? "0" : "-1",
    "data-key": "shared:" + key, onclick: () => setSharedFocus(key, true), onkeydown: (ev) => sharedKeyDown(ev, m),
  },
  thumbFor({ name: m.name }),
  h("div", { class: "row-main" },
    h("div", { class: "row-name" }, m.name),
    h("div", { class: "row-desc", title: madeBy(m) }, madeBy(m)),
    h("div", { class: "row-parts" }, m.kinds.map((k) => h("span", { class: "part" }, k.toUpperCase())))),
  h("span", { class: "pick-size", title: "Version" }, m.version ? versionText(m.version) : ""),
  right);
}

function sharedDetailFor(m) {
  if (!m) {
    return [h("div", { class: "detail-body" },
      h("h2", { class: "detail-name" }, "SHARED BY PLAYERS"),
      h("p", { class: "detail-desc" }, "Mods other players made, from this manager's list and Mod the Show Manager's. "
        + "ADD puts one in your mods switched off, so your game only changes once you switch it on."))];
  }
  let host = "";
  try { host = new URL(m.url).hostname; } catch (err) { host = ""; }
  const kv = [h("dt", {}, "Made by"), h("dd", {}, m.author || "Not named"),
    h("dt", {}, "Version"), h("dd", {}, m.version ? versionText(m.version) : "—"),
    h("dt", {}, "Changes"), h("dd", {}, m.kinds.join(", ") || "—"),
    h("dt", {}, "From"), h("dd", {}, `${listName(m.list)}'s list`),
    h("dt", {}, "Download"), h("dd", {}, host)];
  if (m.in_mods) kv.push(h("dt", {}, "You have"), h("dd", { class: "ok" }, m.in_mods));
  return [h("div", { class: "detail-body" },
    h("div", { class: "detail-head" },
      detailTitle(m.name, m.version),
      h("div", { class: "detail-actions" },
        m.in_mods ? h("span", { class: "detail-flag on" }, "IN YOUR MODS")
          : h("button", { class: "btn mint", type: "button", "data-key": "add:" + sharedKey(m),
            disabled: !!shared.adding, onclick: () => addShared(m) },
          shared.adding === sharedKey(m) ? "ADDING …" : "ADD"))),
    h("p", { class: "detail-desc" }, m.description || "No description."),
    h("p", { class: "mod-note" }, "It comes in switched off. Code in it is marked as someone else's and stays off "
      + "until you switch it on."),
    h("div", { class: "sub-head" }, "About it"),
    h("dl", { class: "kv changes" }, kv))];
}

function renderShared() {
  if (!shared.data && !shared.loading && !statusNote) loadShared(false);
  const list = sharedMods();
  if (list.length && !list.some((m) => sharedKey(m) === shared.focus)) shared.focus = sharedKey(list[0]);
  $("mods-count").textContent = shared.data ? `${list.length} MOD${list.length === 1 ? "" : "S"}` : "";
  $("mod-list").classList.remove("busy");
  $("mods-error").hidden = true;
  $("pick-note").textContent = "Mods other players made. ADD puts one in your mods, switched off.";
  $("pick-note").title = "";
  $("shared-refresh").disabled = shared.loading;
  const listKey = JSON.stringify(["shared", shared.data, shared.focus, shared.loading, shared.adding, statusNote]);
  if (listKey !== lastPickKey) {
    lastPickKey = listKey;
    let rows;
    if (!shared.data) {
      rows = [shared.loading || !statusNote ? h("div", { class: "list-empty" }, "GETTING THE LISTS OF SHARED MODS …")
        : h("div", { class: "list-empty pick-error" }, h("p", {}, statusNote))];
    } else {
      const notes = shared.data.lists.filter((l) => !l.ok).map((l) => h("p", { class: "list-note" },
        `${l.name}'s list: ${l.error}`));
      rows = [...notes, ...list.map((m) => sharedRowFor(m, sharedKey(m) === shared.focus))];
      if (!list.length) rows.push(h("div", { class: "list-empty" }, "NO SHARED MODS TO SHOW"));
    }
    replaceKeyed($("mod-list"), rows);
  }
  fitSizeColumn();
  const mod = list.find((m) => sharedKey(m) === shared.focus) || null;
  const detailKey = JSON.stringify(["shared", mod, shared.adding, shared.data && shared.data.lists.map((l) => l.name)]);
  if (detailKey !== lastPickDetailKey) {
    lastPickDetailKey = detailKey;
    replaceKeyed($("detail"), sharedDetailFor(mod));
  }
}
/** A box whose text scrolls inside it: "more-below" while there is more under its bottom edge (the CSS fades it). */
function watchMoreBelow(el) {
  const update = () => el.classList.toggle("more-below", el.scrollHeight - el.scrollTop - el.clientHeight > 4);
  el.addEventListener("scroll", update, { passive: true });
  el.addEventListener("load", update, true);   // a card picture changes the height once it loads
  new ResizeObserver(update).observe(el);
  new MutationObserver(update).observe(el, { childList: true, subtree: true });
}
watchMoreBelow($("detail"));
watchMoreBelow($("mod-list"));
$("download").addEventListener("click", getMods);

// ---- action bar: status line + Play (on every screen) ----------------------------------
let playHadFocus = false;  // give focus back to Play when it is enabled again
/** Play: disabled with the reason while the server's play_block says so (the user's own
 *  game, an unknown copy, or more than 3 copies running) or a session is busy; a note beside up to 3 test copies. */
function renderPlay() {
  const btn = $("play"), label = $("play-label"), reason = $("play-reason");
  const status = state.session.status;
  let disabled = false, why = "", text = "PLAY";
  if (BUSY.has(status)) {
    disabled = true;
    text = { applying: "APPLYING", building: "BUILDING", starting: "STARTING", running: "IN GAME",
      downloading: "DOWNLOADING", removing: "REMOVING" }[status];
    if (updateRunning()) text = state.update_all.back ? "CHANGING" : "UPDATING";
    else if (extrasRunning()) text = "CHANGING";
  } else if (state.play_block) {
    disabled = true;
    why = state.play_block;
  } else if (state.error) {
    disabled = true;
    why = "Cannot play: " + state.error;
  } else if (state.play_note) {
    why = state.play_note;
  }
  if (disabled && document.activeElement === btn) playHadFocus = true;
  btn.disabled = disabled;
  if (!disabled && playHadFocus) {
    playHadFocus = false;
    if (document.activeElement === document.body) btn.focus();
  }
  btn.classList.toggle("busy", BUSY.has(status));
  btn.classList.toggle("long", text.length > 9);   // DOWNLOADING: a smaller label, so it stays inside the button
  btn.classList.toggle("ready", !disabled);
  label.textContent = text;
  btn.title = why;
  reason.textContent = why;
  reason.title = why;
}

/** The session as one status line: {text, kind: ""|"busy"|"error", progress: 0..1|null, title, wrap}. `wrap`: a text
 *  that takes the lines it needs (what a job ended with, UPDATE EVERYTHING and OFFLINE EXTRAS). */
function statusInfo() {
  const s = state.session;
  if (updateRunning() || extrasRunning()) {   // the box on this screen has the rest of it
    const v = JobProgress.view(s.progress, updateRunning() ? "Updating everything" : EXTRAS_JOB);
    const box = screen === "home" || (screen === "settings" && extrasRunning());
    return { text: v.title + (v.count && !box ? " · " + v.count : ""), kind: "busy",
      progress: box ? null : v.part, title: v.text, wrap: true };
  }
  if (state.extras && state.extras.failed && !(statusNote && pickerShown())) {
    const box = screen === "home" || screen === "settings";
    return { text: "The change of the offline extras is not finished" + (box ? "." : "; HOME says why."), kind: "error",
      progress: null, title: state.extras.failed, wrap: true };
  }
  const failed = state.update_all && state.update_all.resume ? UpdateView.unfinished(s) : "";
  if (failed && !(statusNote && pickerShown())) {
    const what = state.update_all.back ? "Going back to Fastball " + state.update_all.back : "The update";
    return { text: what + " is not finished" + (screen === "home" ? "." : "; HOME says why."), kind: "error", progress: null,
      title: failed, wrap: true };
  }
  const notBack = state.go_back && !state.go_back.hidden ? UpdateView.unfinished(s) : "";
  if (notBack && !(statusNote && pickerShown())) {
    return { text: "Fastball was not changed" + (screen === "home" ? "." : "; HOME says why."), kind: "error", progress: null,
      title: notBack, wrap: true };
  }
  let text = s.message || "", kind = "", progress = null, title = null;
  const wrap = !!text && !BUSY.has(s.status);
  if (s.status === "building") {
    const line = s.last_line || "";
    const m = /\[(\d+)\/(\d+)\]/.exec(line);
    const gen = /^\[gen\] /.test(line) || line.startsWith("Translating game code");
    const chunks = /emitted (\d+)\/(\d+) chunks/.exec(line);
    if (gen && chunks) {
      text = `Translating game code ${chunks[1]}/${chunks[2]}…`; progress = +chunks[1] / +chunks[2];
    } else if (gen) text = "Translating game code…";
    else if (m) { text = `Building ${m[1]}/${m[2]}…`; progress = +m[1] / +m[2]; }
    else text = s.message || "Building…";
    kind = "busy";
  } else if (s.status === "running") {
    text = s.message || "Game running"; kind = "busy";
  } else if (BUSY.has(s.status)) {
    kind = "busy";
  } else if (s.status === "error") {
    kind = "error";
  } else if (!text) {
    // the count fits the bar; which mods is the list above, and the line's tooltip
    const on = state.mods.filter((m) => m.on && !m.code_cant_run).map((m) => m.name);
    text = on.length ? `Ready — ${on.length} mod${on.length === 1 ? "" : "s"} on`
      : "Ready — no mods: plays the normal game";
    if (on.length) title = "Plays with " + on.join(", ");
  }
  if (!kind && statusNote && pickerShown()) return { text: statusNote, kind: "error", progress: null, title: null, wrap: true };
  if (!kind && leftOut().length) {
    text += " · Left out of the build: " + leftOut().map(([b, v]) => (leftOutMods(v).length
      ? leftOutMods(v).map(modNameOf).join(", ") : b)).join(", ");
  }
  return { text, kind, progress, title, wrap };
}

function renderStatus() {
  const { text, kind, progress, title, wrap } = statusInfo();
  setStatus(text, kind, $("status"), title);
  $("status").classList.toggle("wrap", !!wrap);
  const line = $("status").querySelector(".status-text");   // one too long for its room scrolls, with the keys too
  if (wrap && line.scrollHeight > line.clientHeight) line.tabIndex = 0;
  else line.removeAttribute("tabindex");
  $("progress").hidden = progress === null;
  if (progress !== null) $("progress").firstElementChild.style.width = (progress * 100).toFixed(1) + "%";
}

function setStatus(text, kind, el = $("status"), title = null) {
  el.className = "status" + (kind ? " " + kind : "");
  let line = el.querySelector(".status-text");   // kept from poll to poll, with its focus and how far it is scrolled
  if (!line || !el.querySelector(".dot")) {
    line = h("span", { class: "status-text" });
    el.replaceChildren(h("span", { class: "dot" }), line);
  }
  if (line.textContent !== text) line.textContent = text;
  line.title = title || text;
}

$("play").addEventListener("click", async () => {
  const res = await api("/api/play", {});
  if (!res.ok) {
    setStatus(res.data.error || "Play failed.", "error");
    toast(res.data.error || "Play failed.", true);
  }
  poll();
});


// ---- BUILDS & LOGS ---------------------------------------------------------------------
const short = (sha) => (sha ? String(sha).slice(0, 10) : "—");

let lastBuildKey = "";
function renderBuilds() {
  const b = state.build;
  $("rebuild").disabled = isBusy();
  const info = statusInfo();
  setStatus(info.text, info.kind, $("build-status"));
  const key = JSON.stringify(b);
  if (key === lastBuildKey) return;
  lastBuildKey = key;
  const badge = $("build-badge");
  if (!b || b.error) {
    badge.className = "chip warn"; badge.textContent = "UNKNOWN";
    $("build-body").replaceChildren(h("pre", { class: "build-error" }, (b && b.error) || "No build state."));
    return;
  }
  badge.className = "chip " + (b.up_to_date ? "lit" : "warn");
  badge.textContent = b.up_to_date ? "UP TO DATE" : (b.exe ? "NEEDS REBUILD" : "NOT BUILT");
  const built = b.built_from || {};
  const names = [...new Set([...Object.keys(b.needed || {}), ...Object.keys(built)])]
    .filter((name) => name !== "patches" && name !== "exefs");
  const exefsStale = (b.needed || {}).exefs !== built.exefs;
  const rows = names.map((name) => {
    const stale = (b.needed || {})[name] !== built[name];
    return h("tr", {},
      h("td", {}, name),
      h("td", { class: stale ? "stale" : "" }, short(built[name])),
      h("td", {}, short((b.needed || {})[name])));
  });
  $("build-body").replaceChildren(...[
    h("div", { class: "sub-head" }, "Branch heads"),
    h("table", { class: "heads" },
      h("thead", {}, h("tr", {}, h("th", {}, "Branch"), h("th", {}, "Built"), h("th", {}, "Needed"))),
      h("tbody", {}, rows)),
    ...leftOutRows(b),
    ...patchRows(b, built),
    h("dl", { class: "kv" },
      h("dt", {}, "Game ExeFS"),
      h("dd", { class: exefsStale ? "stale" : "", title: "size:mtime of game\\exefs\\main" },
        exefsStale ? "changed since the build (a game update): rebuild" : "as built"),
      h("dt", {}, "Exe"), h("dd", {}, b.exe || "not built yet")),
    b.last_error ? h("div", { class: "sub-head warn" }, "Last build error") : null,
    b.last_error ? h("pre", { class: "build-error" }, b.last_error) : null].filter(Boolean));
}

/** The mods the build left out (off, their branch would not merge), with the files. */
function leftOutRows(b) {
  const entries = Object.entries(b.left_out || {});
  if (!entries.length) return [];
  return [
    h("div", { class: "sub-head warn" }, "Left out of this build"),
    h("table", { class: "heads" },
      h("thead", {}, h("tr", {}, h("th", {}, "Mod"), h("th", {}, "Branch"), h("th", {}, "Why"))),
      h("tbody", {}, entries.map(([branch, v]) => h("tr", {},
        h("td", {}, leftOutMods(v).length ? leftOutMods(v).map(modNameOf).join(", ") : "—"),
        h("td", {}, branch), h("td", { class: "stale" }, leftOutWhy(v)))))),
    h("p", { class: "mod-note" }, "These mods are off, so the build went on without them; "
      + "switching one on rebuilds and shows the error until its branch is fixed."),
  ];
}

/** The code patches part of the build card: the patch text's hash (built / needed) and
 *  every patch set with its switch; nothing when no mod has code patches. */
function patchRows(b, built) {
  const sets = b.patch_sets || [];
  const needed = (b.needed || {}).patches, have = built.patches;
  if (!sets.length && !needed && !have) return [];
  const modName = (id) => (state.mods.find((m) => m.id === id) || {}).name || id;
  return [
    h("div", { class: "sub-head" }, "Code patches"),
    h("table", { class: "heads" },
      h("thead", {}, h("tr", {}, h("th", {}, "Mod"), h("th", {}, "Set"), h("th", {}, "Switch"))),
      h("tbody", {}, sets.map((p) => h("tr", {},
        h("td", { class: leftOutOf(p.mod) ? "stale" : "" },
          modName(p.mod) + (leftOutOf(p.mod) ? " (left out)" : "")),
        h("td", {}, p.name), h("td", {}, p.env))))),
    h("dl", { class: "kv" },
      h("dt", {}, "Patch text"),
      h("dd", { class: needed !== have ? "stale" : "" },
        `built ${short(have)} · needed ${short(needed)}` + (needed !== have ? " (changed)" : ""))),
  ];
}

$("rebuild").addEventListener("click", async () => {
  const res = await api("/api/build", {});
  if (!res.ok) toast(res.data.error || "Cannot build now.", true);
  else { toast("Rebuilding the combined exe …"); showLog("build"); }
  poll();
});

let logWhich = "build";
let logTimer = null;
function showLog(which) { logWhich = which; pollLog(true); }

async function pollLog(reset) {
  clearTimeout(logTimer);
  for (const tab of document.querySelectorAll("#log-tabs [data-log]")) {
    tab.classList.toggle("active", tab.dataset.log === logWhich);
  }
  const pre = $("log");
  const atBottom = reset || pre.scrollHeight - pre.scrollTop - pre.clientHeight < 40;
  const res = await api(`/api/logs?which=${logWhich}&lines=400`);
  if (res.ok) {
    $("log-path").textContent = res.data.path;
    const text = res.data.lines.length ? res.data.lines.join("\n") : "(empty — nothing logged yet)";
    if (pre.textContent !== text) pre.textContent = text;
    if (atBottom) pre.scrollTop = pre.scrollHeight;
  }
  if (screen === "builds") logTimer = setTimeout(() => pollLog(false), 2000);
}
function stopLog() { clearTimeout(logTimer); }

for (const tab of document.querySelectorAll("#log-tabs [data-log]")) {
  tab.addEventListener("click", () => showLog(tab.dataset.log));
}

// ---- SETTINGS ----------------------------------------------------------------------
// "optional" fields may be left empty (saved as null).
const FIELDS = [
  ["game", "Game folder", "path", "The folder Fastball installed the game into."],
  ["setup", "Setup folder", "optional", "The Fastball setup folder you installed the game from."],
  ["mods", "Mods folder", "path"],
  ["theshow", "TheShow folder", "optional"], ["recomp", "Recomp source", "optional"],
  ["build_wt", "Build worktree", "optional"],
  ["build_out", "Build output", "path"],
  ["state", "State folder", "path", "Selection, journal and logs are kept here; a change applies right away."],
  ["port", "Manager port", "port", "Takes effect after the manager restarts."],
  ["packages_port", "Packages server port", "port"],
  ["profile_override", "Profile override", "optional",
    "Leave empty to let the switched-on mods choose the profile."],
  ["always_combined_exe", "Always use the combined exe", "bool"],
  ["text_size", "Text size", "choice", "How big the manager's words and buttons are.",
    [["small", "Small"], ["normal", "Normal"], ["large", "Large"], ["xlarge", "Extra large"]]],
  ["animations", "Animations and moving smoke", "bool",
    "Untick it to stop everything on the page that moves, the smoke behind it too."],
  ["plain_background", "Plain background", "bool", "Shows a plain dark background instead of the smoke and dots."],
  ["developer_tools", "Developer tools", "bool",
    "Shows the Developer mod and the game's start-up switches on CODE MODS; they're for testing and modding."],
];
/** Fields only a developer with a Fastball source clone uses (state.mode "dev"). */
const DEV_FIELDS = new Set(["theshow", "recomp", "build_wt"]);
const isDev = () => !!state && state.mode === "dev";
let loadedSettings = null;
/** A developer field is shown in dev mode; Recomp source and Build worktree also whenever a Recomp source is set,
 *  so a mistyped path (which makes the mode "player") can be put right here. */
const devFieldShown = (key) => isDev() || (key !== "theshow" && !!(loadedSettings && loadedSettings.recomp));

async function loadSettings() {
  const res = await api("/api/settings");
  if (!res.ok) { $("settings-msg").textContent = res.data.error || "Cannot load settings."; return; }
  loadedSettings = res.data;
  applyLooks(loadedSettings);
  $("fields").replaceChildren(...FIELDS.map(([key, label, kind, hint, options]) =>
    fieldFor("f-", key, label, kind, hint, options, loadedSettings[key], DEV_FIELDS.has(key) && !devFieldShown(key))));
  setMsg("settings-msg", "", "");
  renderSettingsSide();
  if (showExtras) {   // the fields above it are there now, so it stays where it is
    showExtras = false;
    $("extras-form").scrollIntoView({ block: "start" });
    $("extras-form").focus({ preventScroll: true });
  }
  loadDisplay();
}

/** One settings field: a tick box ("bool"), a list ("choice": [[value, label]]), a number or a text box. */
function fieldFor(prefix, key, label, kind, hint, options, value, hidden) {
  const id = prefix + key;
  if (kind === "bool") {
    const box = h("div", { class: "field check", "data-field": hint ? null : key },
      h("input", { type: "checkbox", id, checked: !!value, "aria-describedby": hint ? id + "-hint" : null }),
      h("label", { for: id }, label));
    return hint ? h("div", { class: "field check-wrap", "data-field": key }, box,
      h("p", { class: "field-hint", id: id + "-hint" }, hint)) : box;
  }
  const described = hint ? id + "-hint" : null;
  const input = kind === "choice"
    ? h("select", { id, "aria-describedby": described }, options.map(([v, text]) =>
      h("option", { value: v, selected: String(value) === v }, text)))
    : h("input", { type: kind === "port" || kind === "number" ? "number" : "text", id, spellcheck: "false",
      "aria-describedby": described, value: value === null || value === undefined ? "" : String(value) });
  return h("div", { class: "field", "data-field": key, hidden: !!hidden },
    h("label", { for: id }, label), input,
    hint ? h("p", { class: "field-hint", id: described }, hint) : null);
}

/** A field's value as the server takes it. */
function fieldValue(prefix, key, kind) {
  const input = $(prefix + key);
  if (kind === "bool") return input.checked;
  if (kind === "choice") return input.value;
  if (kind === "port") return input.value.trim() === "" ? null : Number(input.value);
  if (kind === "number") return input.value.trim() === "" ? null : Number(input.value);
  if (kind === "optional") return input.value.trim() === "" ? null : input.value.trim();
  return input.value.trim();
}

// ---- SETTINGS > OFFLINE EXTRAS (state.extras, app/extras.py), and its box on HOME ----------------------------
const EXTRAS_JOB = "Changing the offline extras";
const EXTRAS_ROWS = [["equipment", "Road to the Show equipment"], ["diamond_dynasty", "Diamond Dynasty offline"]];
let extrasDraft = null;   // the choice that is not applied yet (ExtrasView.pick); null: what the game has is shown
let showExtras = false;   // HOME's OPEN OFFLINE EXTRAS was pressed: SETTINGS scrolls to it
const extrasJobs = [JobProgress.make(EXTRAS_JOB), JobProgress.make(EXTRAS_JOB)];   // on HOME, and in SETTINGS
$("extras-home-text").after(extrasJobs[0].el);
$("extras-note").before(extrasJobs[1].el);
const extrasRunning = () => !!(state && state.extras && state.extras.running);
$("extras-rows").replaceChildren(...EXTRAS_ROWS.map(([part, title]) => h("fieldset", { class: "choices" },
  h("legend", {}, title), h("div", { class: "choice-row" }, ExtrasView.CHOICES[part].map(([value, name, says]) => {
    const id = `x-${part}-${value}`;
    return h("label", { class: "choice", for: id },
      h("input", { type: "radio", name: "x-" + part, id, value: String(value), disabled: true, "aria-labelledby": id + "-name",
        "aria-describedby": id + "-hint", onchange: () => chooseExtra(part, value) }),
      h("span", { class: "choice-name", id: id + "-name" }, name),
      h("span", { class: "field-hint", id: id + "-hint" }, says));
  })))));

function chooseExtra(part, value) {
  if (!state || !state.extras) return;
  extrasDraft = ExtrasView.pick(extrasDraft || ExtrasView.present(state.extras), part, value);
  renderExtras();
}

function renderExtras() {
  const at = document.activeElement;
  drawExtras();
  keepExtrasFocus(at);
}
/** `at` had the focus. When it was just disabled or went away, its box takes the focus (never STOP, which a second
 *  Enter would press); without the box, the screen's own entry in the top row does. */
function keepExtrasFocus(at) {
  const box = at && at.closest("#extras-box, #extras-form");
  if (!box || (!at.disabled && !at.closest("[hidden]"))) return;
  if (box.hidden) document.querySelector("#nav .pill.active").focus(); else box.focus();
}

function drawExtras() {
  const e = state.extras;
  if (!e) return;
  const running = e.running, status = state.session.status;
  if (extrasDraft && !running && !ExtrasView.differs(e, extrasDraft)) extrasDraft = null;   // the game has it now
  const want = extrasDraft || ExtrasView.present(e);
  const put = (id, text) => { $(id).hidden = !text; if ($(id).textContent !== text) $(id).textContent = text; };
  for (const [part, list] of Object.entries(ExtrasView.CHOICES)) {
    for (const [value, , says] of list) {
      const id = `x-${part}-${value}`, not = part === "equipment" && value === "game" && want.diamond_dynasty;
      const hint = $(id + "-hint"), text = not ? ExtrasView.NOT_GAME : says;
      if ($(id).checked !== (want[part] === value)) $(id).checked = want[part] === value;
      $(id).disabled = running || !!e.cannot || not;
      if (hint.textContent !== text) hint.textContent = text;
    }
  }
  const stopping = running && e.stopping ? "Stopping as soon as this can be left; what is downloaded is kept." : "";
  const warn = running ? "" : ExtrasView.warn(e), note = running ? "" : ExtrasView.note(e, want, status);
  extrasJobs[0].el.hidden = !running;   // in SETTINGS it is in #extras-run
  if (running) for (const job of extrasJobs) job.update(state.session.progress);
  put("extras-warn", warn);
  put("extras-note", stopping);
  if ($("extras-msg").textContent !== note) $("extras-msg").textContent = note;
  $("extras-run").hidden = !running;
  $("extras-foot").hidden = running;
  $("extras-change").disabled = running || isBusy() || !!e.cannot || !ExtrasView.differs(e, want);
  // HOME: a change that runs or failed; while UPDATE EVERYTHING runs, only that
  $("extras-box").hidden = !running && !(e.failed && !(state.update_all && state.update_all.running));
  put("extras-home-text", running ? "" : "The change of the offline extras is not finished.");
  put("extras-home-warn", warn);
  put("extras-home-note", stopping);
  $("extras-open").hidden = running;
  $("extras-home-stop").hidden = !running;
  for (const id of ["extras-stop", "extras-home-stop"]) {
    $(id).disabled = !!e.stopping;
    $(id).textContent = e.stopping ? "STOPPING …" : "STOP";
  }
}

/** CHANGE: ask with what will happen, then begin; the poll shows how it goes. */
async function changeExtras() {
  const want = extrasDraft || ExtrasView.present(state.extras);
  if (!ExtrasView.differs(state.extras, want)) return;
  const lines = ExtrasView.question(state.extras, want).map((text) => h("p", { class: "modal-text" }, text));
  if (!(await confirmDialog(lines, "CHANGE")) || closing) return;
  const noBackup = state.saves && state.saves.failed.extras, extra = noBackup ? await askNoBackup(noBackup) : {};   // support.js
  if (!extra || closing) return;
  const res = await api("/api/extras", { equipment: want.equipment, diamond_dynasty: want.diamond_dynasty, ...extra });
  if (!res.ok) toast(res.data.error || "Cannot change this now.", true);
  poll();
}
async function stopExtras() {
  const res = await api("/api/extras/stop", {});
  if (!res.ok) toast(res.data.error || "Cannot stop the change now.", true);
  poll();
}
$("extras-form").addEventListener("submit", (ev) => { ev.preventDefault(); changeExtras(); });
$("extras-stop").addEventListener("click", stopExtras);
$("extras-home-stop").addEventListener("click", stopExtras);
$("extras-open").addEventListener("click", () => { showExtras = true; location.hash = "#settings"; });

// ---- SETTINGS > GAME DISPLAY: the game's own display settings (its mlb.cfg and the build's) ----------------
const DISPLAY_FIELDS = [
  ["fullscreen", "Full screen", "bool"],
  ["fps", "Frame rate counter", "choice", "Shows the frame rate in a corner of the game.",
    [["off", "Off"], ["fps", "Frame rate"], ["full", "Frame rate and timings"]]],
  ["render_scale", "Render scale", "choice", "How sharp the 3D picture is drawn; higher costs frame rate.",
    [["game", "The game's own"], ["100", "100%"], ["125", "125%"], ["150", "150%"]]],
  ["sharpness", "Sharpness", "number", "From 0 to 100; the game's own is 80."],
];
let loadedDisplay = null;
async function loadDisplay() {
  const res = await api("/api/display");
  if (!res.ok) { setMsg("display-msg", res.data.error || "Cannot read the game's display settings.", "bad"); return; }
  loadedDisplay = res.data;
  $("display-fields").replaceChildren(...DISPLAY_FIELDS.map(([key, label, kind, hint, options]) =>
    fieldFor("d-", key, label, kind, hint, options, loadedDisplay[key])));
  setMsg("display-msg", "", "");
  $("display-msg").title = "Read from " + loadedDisplay.file;
}
$("display-form").addEventListener("submit", async (ev) => {
  ev.preventDefault();
  if (!loadedDisplay) return;
  const changes = {};
  for (const [key, , kind] of DISPLAY_FIELDS) {
    const value = fieldValue("d-", key, kind);
    if (value !== loadedDisplay[key]) changes[key] = value;
  }
  if (!Object.keys(changes).length) { setMsg("display-msg", "Nothing changed.", ""); return; }
  const res = await api("/api/display", changes);
  if (!res.ok) { setMsg("display-msg", res.data.error || "Could not save.", "bad"); return; }
  await loadDisplay();
  const n = res.data.written.length;
  setMsg("display-msg", n === 1 ? "Saved in the game's settings file." : "Saved in the game's settings file and the build's.", "ok");
});

function settingsChanges() {
  const out = {};
  for (const [key, , kind] of FIELDS) {
    const value = fieldValue("f-", key, kind);
    if (value !== loadedSettings[key]) out[key] = value;
  }
  return out;
}

function setMsg(id, text, kind) {
  const el = $(id);
  el.textContent = text;
  el.className = "form-msg" + (kind ? " " + kind : "");
}

$("settings-form").addEventListener("submit", async (ev) => {
  ev.preventDefault();
  for (const el of document.querySelectorAll(".field.bad")) el.classList.remove("bad");
  const changes = settingsChanges();
  if (!Object.keys(changes).length) { setMsg("settings-msg", "Nothing changed.", ""); return; }
  const res = await api("/api/settings", changes);
  if (!res.ok) {
    const err = res.data.error || "Could not save.";
    setMsg("settings-msg", err, "bad");
    const key = Object.keys(changes).find((k) => err.includes(k));
    if (key) document.querySelector(`[data-field="${key}"]`).classList.add("bad");
    return;
  }
  await loadSettings();
  setMsg("settings-msg", "Saved.", "ok");
  statusNote = null;    // the picker fetches its list again on its next draw: Release source may have changed
  pick.catalog = null;
  poll();
});

function renderSettingsSide() {
  for (const key of DEV_FIELDS) {
    const field = document.querySelector(`[data-field="${key}"]`);
    if (field) field.hidden = !devFieldShown(key);
  }
  $("profile-path").textContent = state ? state.profile || "—" : "…";
  const games = (state && state.games_running) || [];
  const busy = isBusy();
  $("backup").disabled = busy || games.length > 0;
  $("backup").title = games.length ? "Close the running game first — " + gamesText(games)
    : busy ? "Wait for the current Play to finish." : "";
  if (window.SupportView) renderSaves();   // support.js
  $("quit").disabled = busy;
  $("restore").disabled = busy;
}

$("backup").addEventListener("click", async () => {
  setMsg("backup-msg", "Backing up …", "");
  $("backup").disabled = true;
  const res = await api("/api/backup-profile", {});
  $("backup").disabled = false;
  if (res.ok) setMsg("backup-msg", "Backed up to " + res.data.path, "ok");
  else setMsg("backup-msg", res.data.error || "Backup failed.", "bad");
});

$("quit").addEventListener("click", async () => {
  const res = await api("/api/quit", {});
  if (!res.ok) { toast(res.data.error || "Cannot quit now.", true); return; }
  clearTimeout(pollTimer);
  stopLog();
  $("gone").hidden = false;
  setTimeout(() => window.close(), 400);
});

// ---- dialogs ---------------------------------------------------------------------------
let modalClose = null;   // closes the open dialog, as Escape does (null: none open)
let modalReturn = null;  // what had focus before it opened

/** A dialog over the page: a title, a body, and buttons [{label, kind, submit, onclick(close)}]. `onSubmit` runs on
 *  Enter or a submit button; `onDismiss` runs when Escape closes it. */
function dialog(title, body, buttons, onSubmit, onDismiss) {
  if (modalClose) modalClose();
  modalReturn = document.activeElement;
  const el = $("modal");
  function close() {
    el.hidden = true;
    el.replaceChildren();
    modalClose = null;
    if (modalReturn && document.contains(modalReturn)) modalReturn.focus();
    modalReturn = null;
  }
  const box = h("form", { class: "modal-box card", autocomplete: "off", novalidate: true,
    onsubmit: (ev) => { ev.preventDefault(); if (onSubmit) onSubmit(); } },
  h("h3", { class: "card-title" }, title), ...body,
  h("div", { class: "row-actions modal-actions" }, buttons.map((b) => h("button", {
    class: "btn " + (b.kind || "ghost"), type: b.submit ? "submit" : "button", "data-key": "modal:" + b.label,
    onclick: b.submit ? null : () => b.onclick(close) }, b.label))));
  el.replaceChildren(box);
  el.hidden = false;
  modalClose = () => { close(); if (onDismiss) onDismiss(); };
  (box.querySelector("input, textarea") || box.querySelector(".btn.mint") || box.querySelector("button")).focus();
}

/** A yes/no question (`text`: a sentence, or the elements to show): resolves true on the action button, false on CANCEL
 *  or Escape. */
function confirmDialog(text, label) {
  return new Promise((resolve) => {
    dialog(label, Array.isArray(text) ? text : [h("p", { class: "modal-text" }, text)], [
      { label, kind: "mint", onclick: (close) => { close(); resolve(true); } },
      { label: "CANCEL", onclick: (close) => { close(); resolve(false); } }],
    null, () => resolve(false));
  });
}

/** A message with an OK button. */
function noticeDialog(title, lines) {
  dialog(title, lines.map((t) => h("p", { class: "modal-text" }, t)),
    [{ label: "OK", kind: "mint", onclick: (close) => close() }]);
}

/** A labelled text field for a dialog (a text area when `multi`). */
function dialogField(id, label, value, multi) {
  return h("div", { class: "field" }, h("label", { for: id }, label),
    multi ? h("textarea", { id, rows: "5", spellcheck: "false" }, value)
      : h("input", { type: "text", id, spellcheck: "false", value }));
}

// ---- MODS: the library, in the order that decides who wins -------------------------------
const KIND_ORDER = ["Gameplay", "Code", "Rosters", "Uniforms", "Stadiums", "Scoreboards", "Bats & Gear",
  "Sounds", "Fonts", "Menus", "Card Art", "Other"];
const MAX_ZIP = 1024 * 1024 * 1024;   // the server refuses a bigger upload (1 GB)
let kindFilter = "ALL";
const openChanges = new Set();   // ids whose SHOW CHANGES panel is open
const changesOf = {};            // id -> {loading} | {files} | {error}
let lastOrderKey = "", lastLibKey = "";
let dragId = null;               // the mod being dragged to a new place

/** The mods in library order (the order that decides who wins), not the folder order of state.mods. */
const libMods = () => [...(state.mods || [])].sort((a, b) => a.position - b.position);
/** Why a mod cannot be switched on (a "_" folder, or parts this version cannot put in the game), else null. */
const libReason = (mod) => (mod.always_off ? "Folders starting with _ are always off." : mod.blocked || null);

/** A mod's picture here: its own preview picture, else what the HOME list shows. */
function libPicture(mod) {
  if (mod.preview) {
    return h("div", { class: "row-thumb", style: { backgroundImage: `url('/api/mods/preview?id=${encodeURIComponent(mod.id)}')` } });
  }
  return thumbFor(mod);
}

/** Send one request, show its refusal, and read the state again; returns the reply. */
async function libCall(path, body, fallback) {
  const res = await api(path, body);
  if (!res.ok) toast(res.data.error || fallback, true);
  await poll();
  return res;
}

const moveMod = (mod, to) => libCall("/api/library/move", { id: mod.id, to }, "Cannot move it now.");

/** A row dropped on `target` (its lower half when `lower`): the same one-step moves as the buttons, one after another. */
async function dropMod(from, target, lower) {
  const ins = target.position + (lower ? 1 : 0);
  const final = ins > from.position ? ins - 1 : ins;
  const steps = final - from.position;
  for (let i = 0; i < Math.abs(steps); i++) {
    const res = await api("/api/library/move", { id: from.id, to: steps > 0 ? "down" : "up" });
    if (!res.ok) { toast(res.data.error || "Cannot move it now.", true); break; }
  }
  await poll();
}

function toggleChanges(mod) {
  if (openChanges.has(mod.id)) { openChanges.delete(mod.id); renderLibrary(); return; }
  openChanges.add(mod.id);
  changesOf[mod.id] = { loading: true };
  renderLibrary();
  loadChanges(mod.id);
}

/** Ask for a mod's changes; the open panel keeps what it shows until the answer comes. */
async function loadChanges(id) {
  const res = await api("/api/mods/changes?id=" + encodeURIComponent(id));
  changesOf[id] = res.ok ? { lines: res.data.lines || [], note: res.data.note || null }
    : { error: res.data.error || "Cannot work out the changes." };
  renderLibrary();
}

/** SHOW CHANGES: the server's plain lines ("Scorebug, all 4 styles: new colours"), each with its raw game paths and
 *  details on hover, who else changes the same thing, a roster's teams, and the warnings; then the sentence on what
 *  the mod changes beyond them (its code, files its own installer writes, or nothing). */
function changesPanel(mod) {
  const c = changesOf[mod.id] || { loading: true };
  let inner;
  if (c.loading) inner = h("p", { class: "mod-note" }, "Working out the changes …");
  else if (c.error) inner = h("p", { class: "mod-note warn" }, c.error);
  else {
    inner = [
      c.lines.length ? h("ul", { class: "change-files" }, c.lines.map((l) => h("li", {},
        // hover shows the game files behind a line; a click (or a tap, with no hover) shows them under it
        h("span", { class: "change-what", title: l.title || null,
          onclick: (ev) => { const p = ev.currentTarget.parentNode.querySelector(".change-paths"); if (p) p.hidden = !p.hidden; } },
        l.text),
        l.title ? h("pre", { class: "change-paths", hidden: true }, l.title) : null,
        l.contest ? h("span", { class: "change-how" + (l.warn ? " warn" : "") }, l.contest) : null,
        l.sub.length ? h("ul", { class: "change-textures" }, l.sub.map((s) => h("li", {}, s))) : null,
        l.notes.length ? h("ul", { class: "change-textures change-notes" }, l.notes.map((n) => h("li", {},
          h("span", { class: "change-how warn" }, n)))) : null))) : null,
      c.note ? h("p", { class: "mod-note" }, c.note) : null];
  }
  return h("div", { class: "lib-changes" }, inner);
}

function libRow(mod, last, busy) {
  const reason = libReason(mod), isOn = mod.on;
  const wins = Object.entries(mod.wins_over || {});
  const sw = h("button", {
    class: "switch" + (isOn ? " on" : ""), type: "button", role: "switch", disabled: !!reason,
    "aria-checked": isOn ? "true" : "false", "aria-label": (isOn ? "Switch off " : "Switch on ") + mod.name,
    title: reason || (isOn ? "On: click to switch it off" : "Off: click to switch it on"),
    "data-key": "lib:switch:" + mod.id, onclick: () => toggleMod(mod),
  }, h("span", { class: "switch-text" }, isOn ? "ON" : "OFF"), h("span", { class: "switch-knob" }));
  const button = (label, action, onclick, disabled, title) => h("button", { class: "btn ghost small", type: "button",
    "data-key": `lib:${action}:${mod.id}`, disabled: !!disabled, title: title || null, onclick }, label);
  const row = h("div", {
    class: "lib-row" + (isOn && !mod.code_cant_run ? " on" : "") + (reason || mod.code_cant_run ? " off-limits" : ""),
    draggable: "true",
    ondragstart: (ev) => {
      dragId = mod.id;
      ev.dataTransfer.effectAllowed = "move";
      ev.dataTransfer.setData("text/plain", mod.id);
      row.classList.add("dragging");
    },
    ondragend: () => { dragId = null; row.classList.remove("dragging"); clearDropMarks(); },
    ondragover: (ev) => {
      if (!dragId || dragId === mod.id) return;
      ev.preventDefault();
      const lower = ev.offsetY > row.clientHeight / 2;
      clearDropMarks();
      row.classList.add(lower ? "drop-after" : "drop-before");
    },
    ondrop: (ev) => {
      if (!dragId) return;
      ev.preventDefault();
      ev.stopPropagation();
      const from = (state.mods || []).find((m) => m.id === dragId);
      const lower = row.classList.contains("drop-after");
      clearDropMarks();
      dragId = null;
      if (from && from.id !== mod.id && !isBusy()) dropMod(from, mod, lower);
    },
  },
  h("div", { class: "lib-pic" }, libPicture(mod)),
  h("div", { class: "lib-info" },
    h("div", { class: "lib-title-line" },
      h("span", { class: "row-name" }, mod.name),
      mod.version ? h("span", { class: "part", title: "Version " + mod.version }, versionText(mod.version)) : null,
      mod.author ? h("span", { class: "lib-by" }, "by " + mod.author) : null),
    h("div", { class: "lib-tags" },
      (mod.kinds || []).map((k) => h("span", { class: "part" }, k.toUpperCase())),
      wins.length ? h("span", { class: "lib-wins",
        title: wins.map(([n, c]) => `${n}: ${c} file${c === 1 ? "" : "s"}`).join("\n") },
      "Wins over " + wins.map(([n]) => n).join(", ")) : null),
    mod.roster_note ? h("p", { class: "lib-roster" }, mod.roster_note) : null),
  mod.code_cant_run ? h("div", { class: "lib-sw" }, h("div", { class: "lib-reason" }, CodeView.CANT_RUN_MOD))
    : h("div", { class: "lib-sw" }, sw, reason ? h("div", { class: "lib-reason" }, reason) : null),
  h("div", { class: "lib-actions" },
    button("MOVE UP", "up", () => moveMod(mod, "up"), mod.position === 0 || busy),
    button("MOVE DOWN", "down", () => moveMod(mod, "down"), last || busy),
    button("SHOW CHANGES", "changes", () => toggleChanges(mod)),
    button("SAVE AS ZIP", "zip", () => saveZip(mod), false,
      "Saves the mod as a zip in the Saved mods folder next to the manager, and opens that folder."),
    button("SHARE", "share", () => shareMod(mod), busy,
      "Saves a zip other players can add, and opens the form to send it in."),
    mod.editable ? button("EDIT INFO", "info", () => editInfo(mod), busy) : null,
    button("REMOVE", "remove", () => removeOne(mod), busy)),
  openChanges.has(mod.id) ? changesPanel(mod) : null);
  return row;
}

/** SHARE: the server packs the share zip, shows its folder and opens the share form; this says what it did. */
async function shareMod(mod) {
  const res = await api("/api/mods/share", { id: mod.id });
  if (!res.ok) { toast(res.data.error || "Cannot share it now.", true); return; }
  const d = res.data;
  const lines = [`Saved ${baseName(d.path)} (${d.files} file${d.files === 1 ? "" : "s"}) in the Shared mods folder `
    + "next to the manager, and opened that folder."];
  if (d.left_out.length) {
    lines.push("Left out, because a share zip only carries pictures, rosters, layouts, code patches, a readme and "
      + "a licence: " + d.left_out.map((g) => (g.path.endsWith("/") ? `${g.path} (${g.files} file${g.files === 1 ? "" : "s"})`
        : g.path)).join(", ") + ".");
  }
  if (d.settings_left_out.length) lines.push("Left out of its mod.json: " + d.settings_left_out.join(", ") + ".");
  lines.push("The share form is open in your browser: attach the zip there and send it. Nothing is sent until you do.");
  noticeDialog("SHARED", lines);
}

function clearDropMarks() {
  for (const el of $("lib-list").querySelectorAll(".drop-before, .drop-after")) el.classList.remove("drop-before", "drop-after");
}

/** ALL, then each kind some mod has, with how many mods have it. */
function kindChips(all) {
  const counts = new Map();
  for (const m of all) for (const k of m.kinds || []) counts.set(k, (counts.get(k) || 0) + 1);
  const rank = (k) => { const i = KIND_ORDER.indexOf(k); return i < 0 ? KIND_ORDER.length : i; };
  const kinds = [...counts.keys()].sort((a, b) => rank(a) - rank(b) || a.localeCompare(b));
  if (kindFilter !== "ALL" && !counts.has(kindFilter)) kindFilter = "ALL";
  const chip = (name, n) => h("button", { class: "chip kchip" + (kindFilter === name ? " lit" : ""), type: "button",
    "data-key": "kind:" + name, "aria-pressed": kindFilter === name ? "true" : "false",
    onclick: () => { kindFilter = name; renderLibrary(); } }, name.toUpperCase(), h("span", { class: "kchip-n" }, n));
  return [chip("ALL", all.length), ...kinds.map((k) => chip(k, counts.get(k)))];
}

function renderLibrary() {
  if (!state) return;
  const all = libMods();
  const counted = all.filter((m) => !m.code_cant_run);   // a mod whose code mods can't run here has no switch
  const on = counted.filter((m) => m.on).length;
  const busy = isBusy();
  $("lib-count").textContent = counted.length ? `${on} OF ${counted.length} ON` : "";
  $("lib-error").hidden = !state.error;
  $("lib-error").textContent = state.error || "";
  for (const id of ["lib-add", "lib-new", "lib-samples", "lib-all-on", "lib-all-off", "lib-remove-off"]) $(id).disabled = busy;
  // what SHOW CHANGES says depends on the order and on what is on: ask again when either moves
  const orderKey = JSON.stringify(all.map((m) => [m.id, m.position, m.on]));
  if (orderKey !== lastOrderKey) {
    const first = lastOrderKey === "";
    lastOrderKey = orderKey;
    if (!first) for (const id of openChanges) if (all.some((m) => m.id === id)) loadChanges(id);
  }
  for (const id of [...openChanges]) if (!all.some((m) => m.id === id)) openChanges.delete(id);
  const key = JSON.stringify([all, kindFilter, busy, [...openChanges], changesOf]);
  if (key === lastLibKey) return;
  lastLibKey = key;
  replaceKeyed($("kind-chips"), kindChips(all));
  const shown = all.filter((m) => kindFilter === "ALL" || (m.kinds || []).includes(kindFilter));
  replaceKeyed($("lib-list"), shown.length ? shown.map((m) => libRow(m, m.position === all.length - 1, busy))
    : [h("div", { class: "list-empty" }, "NO MODS FOUND")]);
}

/** SAVE AS ZIP: the manager saves the zip in its "Saved mods" folder and shows it in Explorer (no browser download). */
async function saveZip(mod) {
  const res = await api("/api/mods/save-zip", { id: mod.id });
  if (!res.ok) { toast(res.data.error || "Cannot save it as a zip now.", true); return; }
  toast(`Saved ${baseName(res.data.path)} in the Saved mods folder`
    + (res.data.replaced ? ", in place of the earlier one," : "") + " and opened it.");
}

async function removeOne(mod) {
  if (!(await confirmDialog(`Delete ${mod.name}? It goes to the Recycle Bin.`, "REMOVE"))) return;
  await libCall("/api/mods/remove", { id: mod.id }, "Cannot remove it now.");
}

function editInfo(mod) {
  const msg = h("div", { class: "form-msg bad" });
  // a mod with textures: whether a jersey logo its pictures paint out also loses its stitching (the normal map)
  const stitch = mod.jerseys ? h("div", { class: "field check" },
    h("input", { type: "checkbox", id: "ei-stitch", checked: !mod.keep_normals }),
    h("label", { for: "ei-stitch", title: "When a picture paints a jersey's logo out, the logo's stitching goes too." },
      "Take a removed logo's stitching out of the jersey")) : null;
  dialog("EDIT INFO", [
    dialogField("ei-name", "Name", mod.name), dialogField("ei-author", "Author", mod.author || ""),
    dialogField("ei-version", "Version", mod.version || ""),
    dialogField("ei-desc", "Description", mod.description || "", true), stitch, msg],
  [{ label: "SAVE", kind: "mint", submit: true }, { label: "CANCEL", onclick: (close) => close() }],
  async () => {
    const res = await api("/api/mods/info", { id: mod.id, name: $("ei-name").value, author: $("ei-author").value,
      version: $("ei-version").value, description: $("ei-desc").value,
      ...(mod.jerseys ? { keep_normals: !$("ei-stitch").checked } : {}) });
    if (!res.ok) { msg.textContent = res.data.error || "Could not save."; return; }
    modalClose();
    poll();
  });
}

function newMod() {
  const msg = h("div", { class: "form-msg bad" });
  dialog("NEW MOD", [dialogField("nm-name", "Name", ""), msg],
    [{ label: "CREATE", kind: "mint", submit: true }, { label: "CANCEL", onclick: (close) => close() }],
    async () => {
      const res = await api("/api/mods/new", { name: $("nm-name").value });
      if (!res.ok) { msg.textContent = res.data.error || "Could not make it."; return; }
      modalClose();
      toast(`Made the mod ${res.data.id}.`);
      poll();
    });
}

async function removeSwitchedOff() {
  if (!(await confirmDialog("Delete every mod that is switched off? They go to the Recycle Bin.",
    "REMOVE SWITCHED-OFF MODS"))) return;
  const res = await libCall("/api/mods/remove-off", {}, "Cannot remove them now.");
  if (!res.ok) return;
  const kept = res.data.kept || [];
  const n = (res.data.removed || []).length;
  const removed = `Removed ${n} mod${n === 1 ? "" : "s"}.`;
  if (kept.length) noticeDialog("KEPT", [removed, ...kept.map((k) => String(k.why || k.id).split("\n")[0])]);
  else toast(removed);
}

/** Send one zip to the manager and add it as a mod. */
async function addZip(file) {
  if (file.size > MAX_ZIP) { toast("This zip is too big to add (over 1 GB).", true); return; }
  toast(`Adding ${file.name} …`);
  let up;
  try {
    const resp = await fetch("/api/upload", { method: "POST", body: file,
      headers: { "Content-Type": "application/zip", "X-File-Name": encodeURIComponent(file.name) } });
    up = { ok: resp.ok, data: await resp.json().catch(() => ({})) };
  } catch (err) {
    up = { ok: false, data: { error: "The manager is not answering." } };
  }
  if (!up.ok) { toast(up.data.error || "Could not send the zip.", true); return; }
  const res = await api("/api/mods/import", { upload: up.data.upload });
  if (!res.ok) { toast(res.data.error || "Could not add the zip.", true); return; }
  toast(`Added ${res.data.id}.`);
  await poll();
}

async function addZips(files) {
  for (const file of files) await addZip(file);
}

$("lib-add").addEventListener("click", () => $("zip-input").click());
$("zip-input").addEventListener("change", (ev) => {
  const files = [...ev.target.files];
  ev.target.value = "";
  addZips(files);
});
$("lib-new").addEventListener("click", newMod);
$("lib-all-on").addEventListener("click", () => libCall("/api/library/all", { on: true }, "Cannot change the mods now."));
$("lib-all-off").addEventListener("click", () => libCall("/api/library/all", { on: false }, "Cannot change the mods now."));
$("lib-remove-off").addEventListener("click", removeSwitchedOff);
$("lib-samples").addEventListener("click", sampleMods);

// ---- SAMPLE MODS: ready-made mods built from your own game files (app/samples.py) -----------------------------
/** The SAMPLE MODS dialog: a row per sample with MAKE, or why it can't be made, or that you have it already. */
async function sampleMods() {
  const res = await api("/api/samples");
  if (!res.ok) { toast(res.data.error || "Cannot list the sample mods now.", true); return; }
  const rows = res.data.samples.map((s) => {
    const club = s.clubs ? h("select", { class: "sample-club", "aria-label": "Club" },
      s.clubs.map((c) => h("option", { value: c.id }, c.name))) : null;
    const make = async (ev) => {
      ev.target.disabled = true;
      ev.target.textContent = "MAKING …";
      const r = await api("/api/samples/make", { id: s.id, club: club ? club.value : undefined });
      if (!r.ok) { toast(r.data.error || "Cannot make it now.", true); ev.target.disabled = false; ev.target.textContent = "MAKE"; return; }
      toast(`Made ${r.data.id}; switch it on in the list to use it.`);
      ev.target.replaceWith(h("span", { class: "sample-made" }, "IN YOUR MODS"));
      if (club) club.disabled = true;
      poll();
    };
    const action = s.made ? h("span", { class: "sample-made" }, "IN YOUR MODS")
      : s.why ? null
        : h("button", { class: "btn mint small", type: "button", "data-key": "sample:" + s.id, onclick: make,
          title: "Makes this mod in your mods folder, switched off." }, "MAKE");
    return h("div", { class: "sample-row" },
      h("div", { class: "sample-text" },
        h("div", { class: "sample-name" }, s.name),
        h("p", { class: "sample-what" }, s.text + (s.note ? " " + s.note : "")),
        s.why && !s.made ? h("p", { class: "sample-why" }, s.why) : null),
      h("div", { class: "sample-act" }, s.made ? null : club, action));
  });
  dialog("SAMPLE MODS", [
    h("p", { class: "modal-text" }, "Each one is made from your own game's files as a normal mod, switched off at the bottom of your list. Switch it on, change it or remove it like any other."),
    h("div", { class: "sample-list" }, rows)],
  [{ label: "CLOSE", kind: "ghost", onclick: (close) => close() }]);
}

// a zip dropped anywhere on the screen is added; a row being dragged is not a file
const hasFiles = (ev) => !!ev.dataTransfer && [...ev.dataTransfer.types].includes("Files");
const modsScreen = $("screen-mods");
modsScreen.addEventListener("dragover", (ev) => {
  if (hasFiles(ev)) { ev.preventDefault(); modsScreen.classList.add("dropping"); }
});
modsScreen.addEventListener("dragleave", (ev) => {
  if (!modsScreen.contains(ev.relatedTarget)) modsScreen.classList.remove("dropping");
});
modsScreen.addEventListener("drop", (ev) => {
  modsScreen.classList.remove("dropping");
  if (!hasFiles(ev)) return;
  ev.preventDefault();
  addZips([...ev.dataTransfer.files]);
});

// ---- CODE MODS: every code mod with its own switch, and the Developer box ---------------------
const MAX_PATCH = 1024 * 1024;   // the server refuses a bigger .patch file (1 MB)
let codeData = null;             // last GET /api/code
let codeQuery = "";
let lastCodeKey = "";
let codeLoading = false;

async function loadCode() {
  if (codeLoading) return;
  codeLoading = true;
  try {
    const res = await api("/api/code");
    codeData = res.ok ? res.data
      : { error: res.data.error || "Cannot read the code mods.", sets: [], startup: { switches: [], pending: false } };
  } finally {
    codeLoading = false;
  }
  renderCode();
}

async function codeCall(path, body, fallback) {
  const res = await api(path, body);
  if (!res.ok) toast(res.data.error || fallback, true);
  await loadCode();
  return res;
}

const codeKey = (s) => `${s.mod}:${s.name}`;

/** The sentence a switch or dial held by a preset mod (one with "code_settings") answers a click with. */
const heldText = (by) => `${by} sets this while it is on; switch ${by} off to change it.`;

/** A code mod's title line: its readable name (the raw one on hover), its tags, and "in <mod>" when needed. */
function codeTitle(s, w) {
  return h("div", { class: "lib-title-line" },
    h("span", { class: "row-name", title: w.name !== s.name ? s.name : null }, w.name),
    (s.tags || []).map((t) => h("span", { class: "part" }, t.toUpperCase())),
    w.by ? h("span", { class: "lib-by" }, w.by) : null);
}

/** A row under CAN'T RUN HERE: its words and its plain reason, no switch (it would do nothing). */
function cantRow(s) {
  const w = CodeView.rowWords(s, true);
  return h("div", { class: "code-row off-limits", "data-key": "code:" + codeKey(s) },
    h("div", { class: "code-info" },
      codeTitle(s, w),
      w.desc ? h("p", { class: "code-desc" }, w.desc) : null,
      w.reason ? h("p", { class: "code-line warn" }, w.reason.text) : null));
}

function codeRow(s, busy) {
  const blocked = !!s.problem;
  const w = CodeView.rowWords(s, false);
  if ((s.set_by || s.kept_off) && !blocked) {   // a preset mod that is on, or its own mod, holds it: locked, a click says why
    const why = s.kept_off || heldText(s.set_by);
    const sw = h("button", { class: "switch locked" + (s.switch ? " on" : ""), type: "button", role: "switch",
      "aria-checked": s.switch ? "true" : "false", "aria-disabled": "true", title: why,
      "data-key": "code:switch:" + codeKey(s), onclick: () => toast(why) },
    h("span", { class: "switch-text" }, s.switch ? "ON" : "OFF"), h("span", { class: "switch-knob" }));
    return h("div", { class: "code-row held" + (s.on ? " on" : ""), "data-key": "code:" + codeKey(s) },
      h("div", { class: "code-info" },
        codeTitle(s, w),
        w.desc ? h("p", { class: "code-desc" }, w.desc) : null,
        h("p", { class: "code-line" }, s.kept_off || `Set by ${s.set_by}.`),
        (s.dials || []).map((d) => codeDial(s, d, busy))),
      h("div", { class: "lib-sw" }, sw));
  }
  const sw = h("button", {
    class: "switch" + (s.switch && !blocked ? " on" : ""), type: "button", role: "switch", disabled: blocked || busy,
    "aria-checked": s.switch && !blocked ? "true" : "false",
    "aria-label": (s.switch ? "Switch off " : "Switch on ") + w.name,
    title: blocked ? s.reason : s.switch ? "On: click to switch it off" : "Off: click to switch it on",
    "data-key": "code:switch:" + codeKey(s),
    onclick: () => codeCall("/api/code/switch", { mod: s.mod, name: s.name, on: !s.switch }, "Cannot switch it now."),
  }, h("span", { class: "switch-text" }, s.switch && !blocked ? "ON" : "OFF"), h("span", { class: "switch-knob" }));
  const modOff = !blocked && s.switch && !s.mod_on;
  return h("div", { class: "code-row" + (s.on ? " on" : "") + (blocked ? " off-limits" : ""), "data-key": "code:" + codeKey(s) },
    h("div", { class: "code-info" },
      codeTitle(s, w),
      w.desc ? h("p", { class: "code-desc" }, w.desc) : null,
      s.foreign ? h("p", { class: "code-line warn" }, s.foreign) : null,
      w.reason ? h("p", { class: "code-line" + (w.reason.warn ? " warn" : "") }, w.reason.text) : null,
      modOff ? h("p", { class: "code-line warn" }, `Its mod, ${s.mod_name}, is off; switch it on under MODS to use this.`) : null,
      s.runs !== null && s.runs !== undefined
        ? h("p", { class: "code-line" + (s.ran_on && s.runs === 0 && !s.shared_ran ? " warn" : "") },   // on in that game, never ran (a set sharing its spot with one that ran: no fault)
          `Ran ${Number(s.runs).toLocaleString()} time${s.runs === 1 ? "" : "s"} ` +
          (codeData && codeData.last_game && codeData.last_game.in_progress ? "since the game started." : "in your last game.")) : null,
      (s.dials || []).map((d) => codeDial(s, d, busy || blocked))),
    h("div", { class: "lib-sw" }, sw));
}

/** Digits a dial's number is shown with: as many as its step has (0.25 -> 2). */
function dialDigits(step) {
  const text = String(step || "");
  return text.includes(".") ? Math.min(text.split(".")[1].length, 4) : 0;
}

/** A dial's slider: the number beside it follows the slider, and letting go saves it for the next game. */
function codeDial(s, d, disabled) {
  if (d.value === undefined) {   // a #turns dial with no #dial line in its file: nothing to turn
    return h("div", { class: "code-dial off" }, h("span", { class: "code-dial-name" }, d.label || d.name),
      h("span", { class: "code-dial-note" }, "This dial has no range in its file, so it can't be turned."));
  }
  if (!d.read) {   // no site of a code mod in the game loads it
    return h("div", { class: "code-dial off" }, h("span", { class: "code-dial-name" }, d.label || d.name),
      h("span", { class: "code-dial-note" }, "Nothing in this game reads this dial yet."));
  }
  const digits = dialDigits(d.step);
  const shown = h("span", { class: "code-dial-value" }, Number(d.value).toFixed(digits));
  if (d.set_by) {   // held by a preset mod: its number, read-only; a click says why
    return h("div", { class: "code-dial held", title: heldText(d.set_by), onclick: () => toast(heldText(d.set_by)) },
      h("span", { class: "code-dial-name" }, d.label || d.name),
      h("input", { type: "range", min: d.low, max: d.high, step: d.step, value: d.value, tabindex: "-1",
        "aria-label": `${d.label || d.name}, set by ${d.set_by}`, "aria-readonly": "true", style: { pointerEvents: "none" } }),
      shown);
  }
  const input = h("input", {
    type: "range", min: d.low, max: d.high, step: d.step, value: d.value, disabled,
    "aria-label": d.label || d.name, "data-key": "dial:" + codeKey(s) + ":" + d.name,
    oninput: (ev) => { shown.textContent = Number(ev.target.value).toFixed(digits); },
    onchange: (ev) => codeCall("/api/code/dial", { mod: s.mod, name: d.name, value: Number(ev.target.value) },
      "Cannot turn it now."),
  });
  return h("div", { class: "code-dial" }, h("span", { class: "code-dial-name" }, d.label || d.name), input, shown);
}

/** The LAST GAME box: what the game's own log recorded in the last game played with the mods' game exe. */
function lastGameBox() {
  const last = (codeData && codeData.last_game) || {};
  const v = last.values;
  const playing = last.in_progress
    ? h("p", { class: "code-line warn" }, v ? "Game in progress. These numbers are from the game before it." : "Game in progress.")
    : null;
  if (!v) return [playing || h("p", { class: "panel-note" }, "After a game, what it recorded shows here.")];
  const rows = [];
  const add = (label, text) => rows.push(h("div", { class: "last-row" }, h("span", {}, label), h("b", {}, text)));
  if (v.hardest_hit !== null) add("Hardest hit", `${v.hardest_hit.toFixed(1)} mph`);
  if (v.hardest_bunt !== null) add("Hardest bunt", `${v.hardest_bunt.toFixed(1)} mph`);
  if (v.air_density !== null) add("Air density", v.air_density.toFixed(4));
  if (v.pitch_break !== null) add("Pitch break", `${v.pitch_break.toFixed(2)} ft on average (${v.pitches} pitches)`);
  if (v.pci_error !== null) add("PCI off by", `${v.pci_error.toFixed(2)} on the last swing`);
  const when = last.when ? new Date(last.when * 1000).toLocaleString() : "";
  return [
    playing,
    rows.length ? h("div", { class: "last-list" }, rows) : h("p", { class: "panel-note" }, "The last game recorded no hits, pitches or swings."),
    when ? h("p", { class: "code-line" }, `From the game that ended ${when}.`) : null,
  ];
}

function startupBox(busy) {
  const st = (codeData && codeData.startup) || { switches: [], pending: false };
  return [
    st.pending ? h("p", { class: "code-line warn" }, "Your changes here go into the game at your next Play.") : null,
    h("div", { class: "startup-list" }, st.switches.map((sw) => h("label", { class: "startup-item" },
      h("input", { type: "checkbox", checked: sw.on, disabled: busy, "data-key": "startup:" + sw.name,
        onchange: (ev) => codeCall("/api/code/startup", { name: sw.name, on: ev.target.checked }, "Cannot change it now.") }),
      h("span", { class: "startup-text" }, h("b", {}, sw.name), h("span", {}, sw.text))))),
  ];
}

/** CAN'T RUN HERE starts closed; opening it is remembered in this browser. */
const CANT_KEY = "codeCantRunOpen";
let cantOpen = (() => { try { return localStorage.getItem(CANT_KEY) === "open"; } catch (err) { return false; } })();
function toggleCant() {
  cantOpen = !cantOpen;
  try { localStorage.setItem(CANT_KEY, cantOpen ? "open" : "closed"); } catch (err) { /* storage blocked: memory only */ }
  renderCode();
}

/** Each mod's section starts closed; the ones opened are remembered in this browser. While searching, every section
 *  with a match is open (closing one lasts until the search changes); clearing the search brings back the ones the
 *  player had open. */
const SECTIONS_KEY = "codeOpenSections";
let openSections = (() => {
  try { return CodeView.readOpen(localStorage.getItem(SECTIONS_KEY)); } catch (err) { return new Set(); }
})();
let searchShut = new Set();
function toggleSection(id) {
  if (codeQuery.trim()) {
    if (searchShut.has(id)) searchShut.delete(id); else searchShut.add(id);
  } else {
    if (openSections.has(id)) openSections.delete(id); else openSections.add(id);
    try { localStorage.setItem(SECTIONS_KEY, JSON.stringify([...openSections])); } catch (err) { /* memory only */ }
  }
  renderCode();
}

/** ALL ON / ALL OFF of one mod: its switches one after another, then the list again. */
let codeBulkBusy = false;
async function switchAll(b) {
  if (codeBulkBusy) return;
  codeBulkBusy = true;
  renderCode();
  try {
    for (const s of b.targets) {
      const res = await api("/api/code/switch", { mod: s.mod, name: s.name, on: b.on });
      if (!res.ok) { toast(res.data.error || "Cannot switch them now.", true); break; }
    }
  } finally {
    codeBulkBusy = false;
  }
  await loadCode();
}

/** One mod's section: a header that opens and closes it (its name, how many code mods it has and how many are on, its
 *  ALL ON / ALL OFF, and the mod's own switch, as on MODS), and when open its code mods inset under it. */
function codeSection(sec, rows, open, index, busy) {
  const bodyId = "code-sec-body-" + index;
  const b = CodeView.bulk(sec);
  const ms = CodeView.modSwitch(sec, state && state.mods);
  const mod = ms && (state.mods || []).find((m) => m.id === ms.id);
  return h("div", { class: "code-sec" + (open ? " open" : "") + (sec.on ? " lit" : ""), "data-key": "sec:" + sec.id },
    h("div", { class: "code-sec-head" },
      h("button", { class: "code-sec-h", type: "button", "aria-expanded": open ? "true" : "false",
        "aria-controls": bodyId, "data-key": "sec-toggle:" + sec.id,
        title: open ? `Hides the code mods in ${sec.name}.` : `Shows the code mods in ${sec.name}.`,
        onclick: () => toggleSection(sec.id) },
      h("span", { class: "code-sec-arrow", "aria-hidden": "true" }),
      h("span", { class: "code-sec-name" }, String(sec.name).toUpperCase()),
      h("span", { class: "code-sec-sum" }, CodeView.summary(sec))),
      b ? h("button", { class: "btn ghost small code-sec-all", type: "button", disabled: busy || codeBulkBusy,
        "data-key": "sec-all:" + sec.id,
        title: b.on ? `Switches on every code mod in ${sec.name}.` : `Switches off every code mod in ${sec.name}.`,
        onclick: () => switchAll(b) }, b.label) : null,
      ms ? h("button", { class: "switch code-sec-sw" + (ms.on ? " on" : ""), type: "button", role: "switch",
        "aria-checked": ms.on ? "true" : "false", "aria-label": (ms.on ? "Switch off " : "Switch on ") + sec.name,
        title: ms.title, disabled: busy, "data-key": "sec-sw:" + sec.id,
        onclick: async () => { await toggleMod(Object.assign({}, mod, { on: ms.on })); await loadCode(); } },
      h("span", { class: "switch-text" }, ms.label), h("span", { class: "switch-knob" })) : null),
    open ? h("div", { class: "code-sec-body", id: bodyId },
      CodeView.subgroups(sec, rows).flatMap((g) => [
        g.group ? h("h4", { class: "code-sub-h" }, String(g.group).toUpperCase()) : null,
        ...g.sets.map((s) => codeRow(s, busy)),
      ])) : null);
}

function renderCode() {
  if (!state || screen !== "code") return;
  const busy = isBusy();
  const data = codeData || { sets: [], startup: { switches: [], pending: false } };
  const sets = data.sets || [];
  const q = codeQuery.trim().toLowerCase();
  const { main } = CodeView.split(sets);
  const { cant } = CodeView.split(q ? sets.filter((s) => CodeView.matches(s, q)) : sets);
  const key = JSON.stringify([data, q, busy, cantOpen, [...openSections], [...searchShut], codeBulkBusy]);
  if (key === lastCodeKey) return;
  lastCodeKey = key;
  $("code-count").textContent = CodeView.countText(sets);
  $("code-error").hidden = !data.error;
  $("code-error").textContent = data.error || "";
  for (const id of ["code-add", "code-start"]) $(id).disabled = busy;
  const nodes = CodeView.visible(CodeView.sections(main), q).map(({ sec, rows }, i) =>
    codeSection(sec, rows, CodeView.isOpen(sec.id, openSections, q, searchShut), i, busy));
  if (cant.length) {   // code mods the manager can't build: out of the way, closed unless opened before
    nodes.push(h("div", { class: "code-group code-cant" + (cantOpen ? " open" : ""), "data-key": "group:cant" },
      h("button", { class: "code-cant-h", type: "button", "aria-expanded": cantOpen ? "true" : "false",
        title: cantOpen ? "Hides the code mods that can't run here." : "Shows the code mods that can't run here.",
        "data-key": "code-cant-toggle", onclick: toggleCant },
      h("span", { class: "code-cant-arrow", "aria-hidden": "true" }), CodeView.cantTitle(cant.length)),
      cantOpen ? cant.map(cantRow) : null));
  }
  replaceKeyed($("code-list"), nodes.length ? nodes : [h("div", { class: "list-empty" },
    codeData === null ? "READING THE CODE MODS …" : sets.length ? "NO CODE MOD MATCHES" : "NO CODE MODS YET")]);
  $("startup-box").hidden = !(data.startup && data.startup.shown);   // SETTINGS' Developer tools
  replaceKeyed($("startup-list"), startupBox(busy));
  replaceKeyed($("last-game"), lastGameBox());
}

/** ADD A CODE MOD: a .patch goes into My Code Mods, a .zip is added as a mod (as on MODS). */
async function addCodeFiles(files) {
  for (const file of files) {
    if (/\.zip$/i.test(file.name)) {
      await addZip(file);
      continue;
    }
    if (!/\.patch$/i.test(file.name)) { toast(`${file.name} is not a .patch or .zip file.`, true); continue; }
    if (file.size > MAX_PATCH) { toast(`${file.name} is too big to be a code mod (over 1 MB).`, true); continue; }
    const res = await api("/api/code/add", { name: file.name, text: await file.text() });
    if (!res.ok) { toast(res.data.error || "Could not add it.", true); continue; }
    toast(`Added ${res.data.name} to My Code Mods. Switch its code mods on here; the next Play then builds the game, which takes a few minutes.`);
  }
  await poll();
  await loadCode();
}

$("code-add").addEventListener("click", () => $("code-input").click());
$("code-input").addEventListener("change", (ev) => {
  const files = [...ev.target.files];
  ev.target.value = "";
  addCodeFiles(files);
});
$("code-start").addEventListener("click", async () => {
  const res = await api("/api/code/start", {});
  if (!res.ok) { toast(res.data.error || "Could not start one.", true); return; }
  toast(`Made ${baseName(res.data.path)} in My Code Mods and opened its folder. Once one of its code mods is switched on, the next Play builds the game, which takes a few minutes.`);
  await poll();
  await loadCode();
});
$("code-search").addEventListener("input", (ev) => { codeQuery = ev.target.value; searchShut = new Set(); renderCode(); });

// ---- Mod the Show Manager, and putting the game back -------------------------------------
async function askThenPost(text, label, path, fallback) {
  if (!(await confirmDialog(text, label))) return;
  const res = await api(path, {});
  if (!res.ok) toast(res.data.error || fallback, true);
  poll();
}

$("mtsm-bring").addEventListener("click", () => askThenPost(
  "Copy Mod the Show Manager's mods into this manager? Its own folders stay as they are.",
  "BRING IN ITS MODS", "/api/mtsm/bring-in", "Cannot bring them in now."));
$("mtsm-undo").addEventListener("click", () => askThenPost(
  (state.mtsm && state.mtsm.exe_swapped)
    ? "Put back the game files Mod the Show Manager replaced, and its saved mlb.exe? Close the game first."
    : "Put back the game files Mod the Show Manager replaced? Close the game first.",
  "UNDO ITS CHANGES", "/api/mtsm/undo", "Cannot undo its changes now."));
$("restore").addEventListener("click", () => askThenPost(
  "Switch off every mod that changes game files and put every original file back? Your mods stay downloaded, so you can switch them on again later. What you chose in SETTINGS > OFFLINE EXTRAS stays in the game.",
  "PUT THE GAME BACK TO HOW IT WAS", "/api/restore", "Cannot put the game back now."));

// ---- start ---------------------------------------------------------------------------
api("/api/settings").then((res) => { if (res.ok) applyLooks(res.data); });
route();
poll();
