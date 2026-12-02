"use strict";
/* ROSTERS screen: teams by level, a team's players, the player editor (player, ratings, gear, face), and the
 * league tools (import/export, Arcade Rosters, Team Builder Names, Swap a University). Changes go into a roster
 * mod through /api/rosters/...; nothing here writes the game. Loaded after app.js and uses its helpers (h, api,
 * toast, dialog, confirmDialog, noticeDialog, replaceKeyed, $). */

const ros = {
  data: null,          // GET /api/rosters
  level: "mlb",
  team: null,          // the team shown: a number, "free", or null
  teamData: null,
  player: null,        // the player shown (index)
  playerData: null,
  tab: "player",
  query: "",
  found: null,
  busy: false,
};

const ROS_RATINGS = [
  ["contact_vs_l", "Contact vs L"], ["contact_vs_r", "Contact vs R"], ["power_vs_l", "Power vs L"],
  ["power_vs_r", "Power vs R"], ["vision", "Vision"], ["discipline", "Discipline"], ["clutch", "Clutch"],
  ["bunting", "Bunting"], ["speed", "Speed"], ["stealing", "Stealing"], ["arm_strength", "Arm strength"],
  ["arm_accuracy", "Arm accuracy"], ["fielding", "Fielding"], ["reaction", "Reaction"], ["durability", "Durability"],
  ["blocking", "Blocking"], ["potential", "Potential"], ["stamina", "Stamina"], ["pitching_clutch", "Pitching clutch"],
  ["h_per_9", "Hits per 9"], ["hr_per_9", "HRs per 9"], ["k_per_9", "Ks per 9"], ["bb_per_9", "BBs per 9"]];
const ROS_GEAR = [
  ["bat", "Bat"], ["bat_grip", "Bat grip"], ["batting_gloves", "Batting gloves"], ["glove", "Glove"],
  ["cleats", "Cleats"], ["elbow_guard", "Elbow guard"], ["shin_guard", "Shin guard"], ["wrist_guard", "Wrist guard"],
  ["sleeve", "Sleeve"], ["eyewear", "Eyewear"], ["catcher_mask", "Catcher mask"],
  ["chest_protector", "Chest protector"], ["leg_guards", "Leg guards"]];
const ROS_POSITIONS = ["P", "C", "1B", "2B", "3B", "SS", "LF", "CF", "RF"];
const ROS_BODIES = {
  "": ["Leave the builds as they are", null],
  big: ["Big all over", { neck: 165, shoulders: 175, sleeves: 170, spine: 160, collarbone: 165, hips: 170,
    thighs: 175, glutes: 170, arms: 175, weight: 170 }],
  slim: ["Slim", { neck: 105, shoulders: 100, sleeves: 100, spine: 115, collarbone: 105, hips: 100, thighs: 100,
    glutes: 100, arms: 100, weight: 100 }],
  strong: ["Strong arms and shoulders", { shoulders: 185, arms: 190, sleeves: 180, collarbone: 175 }],
};

const rosRoot = () => $("rosters-root");

async function rosGet(path) {
  const res = await api(path);
  if (!res.ok) toast(res.data.error || "The rosters can't be read now.", true);
  return res.ok ? res.data : null;
}

/** One change through /api/rosters/edit (or another POST); then everything shown is read again. */
async function rosPost(path, body, done) {
  if (ros.busy) return null;
  ros.busy = true;
  try {
    const res = await api(path, body);
    if (!res.ok) { toast(res.data.error || "That change could not be saved.", true); return null; }
    if (done !== false) toast(res.data.message || "Saved.");
    await rosReload();
    return res.data;
  } finally {
    ros.busy = false;
  }
}

async function rosReload() {
  const data = await rosGet("/api/rosters");
  if (data) ros.data = data;
  if (ros.team !== null) ros.teamData = await rosGet("/api/rosters/team?t=" + ros.team);
  if (ros.player !== null) ros.playerData = await rosGet("/api/rosters/player?i=" + ros.player);
  if (ros.query) ros.found = await rosGet("/api/rosters/search?q=" + encodeURIComponent(ros.query));
  rosRender();
}

async function rosOpenTeam(t) {
  ros.team = t;
  ros.teamData = await rosGet("/api/rosters/team?t=" + t);
  rosRender();
}

async function rosOpenPlayer(i) {
  ros.player = i;
  ros.playerData = await rosGet("/api/rosters/player?i=" + i);
  rosRender();
}

const rosFrom = (names) => (names && names.length ? h("p", { class: "ros-from" },
  "Changed by " + names.join(", ") + (names.length > 1 ? "; you see " + names[names.length - 1] + "'s change." : ".")) : null);

// ---- left: teams --------------------------------------------------------------------------------------------------
function rosTeamsPanel() {
  const d = ros.data;
  const levels = h("div", { class: "pick-tabs ros-levels" }, d.levels.map((lv) => h("button", {
    class: "pill small" + (ros.level === lv.key ? " active" : ""), type: "button", "data-key": "ros-level:" + lv.key,
    onclick: () => { ros.level = lv.key; ros.query = ""; ros.found = null; if (lv.key === "free") rosOpenTeam("free"); else rosRender(); },
  }, lv.label)));
  const search = h("input", { class: "code-search", type: "search", id: "ros-search", placeholder: "Search teams and players",
    spellcheck: "false", "aria-label": "Search teams and players", value: ros.query,
    onchange: async (ev) => {
      ros.query = ev.target.value.trim();
      ros.found = ros.query ? await rosGet("/api/rosters/search?q=" + encodeURIComponent(ros.query)) : null;
      rosRender();
    } });
  let rows;
  if (ros.found) {
    rows = [...ros.found.teams.map(rosTeamRow), ...ros.found.players.map((p) => h("button", {
      class: "ros-row" + (ros.player === p.i ? " lit" : ""), type: "button", "data-key": "ros-find:" + p.i,
      onclick: () => rosOpenPlayer(p.i) }, h("span", { class: "ros-name" }, `${p.first} ${p.last}`),
    h("span", { class: "ros-meta" }, `${p.pos} · #${p.number} · ${p.overall}`)))];
    if (!rows.length) rows = [h("div", { class: "list-empty" }, "NOTHING FOUND")];
  } else if (ros.level === "free") {
    rows = [h("p", { class: "lib-hint" }, `${d.free_count} free agents; their list is in the middle.`)];
  } else {
    rows = d.teams.filter((t) => t.level === ros.level).map(rosTeamRow);
  }
  const target = h("select", { id: "ros-target", "aria-label": "The mod your changes go into",
    onchange: async (ev) => { await rosPost("/api/rosters/target", { id: ev.target.value }, false); } },
  d.targets.map((t) => h("option", { value: t.id, selected: t.id === d.target ? true : null },
    t.name + (t.new ? " (made when you save)" : t.on ? "" : " (off)"))));
  const tool = (label, onclick, title) => h("button", { class: "btn ghost small", type: "button", title: title || null,
    "data-key": "ros-tool:" + label, onclick }, label);
  return h("section", { class: "panel ros-teams" },
    h("div", { class: "panel-head" }, h("h2", { class: "panel-h" }, "ROSTERS"),
      h("span", { class: "panel-count" }, `${d.teams.length} TEAMS`)),
    h("p", { class: "lib-hint ros-base" }, d.base),
    h("p", { class: "lib-hint" }, d.where), h("p", { class: "lib-hint" }, d.careers),
    d.target_on ? null : h("p", { class: "lib-hint" },
      "The mod your changes go into is off; its changes show here and go into the game once it is on."),
    d.notes.length ? h("details", { class: "ros-notes" }, h("summary", {}, `${d.notes.length} note${d.notes.length === 1 ? "" : "s"} on the roster mods`),
      h("ul", {}, d.notes.map((n) => h("li", {}, n)))) : null,
    search, levels, h("div", { class: "ros-list" }, rows),
    h("div", { class: "ros-saving" }, h("label", { for: "ros-target" }, "SAVING TO"), target),
    h("div", { class: "lib-bar ros-tools" },
      tool("IMPORT A ROSTER FILE", rosImport, "Adds a roster file to the mod your changes go into."),
      tool("EXPORT ALL 30 MLB TEAMS", () => rosDownload("/api/rosters/export?teams=mlb"),
        "Saves every MLB team as one roster file."),
      tool("SAVE A SAMPLE FILE TO EDIT", () => rosDownload("/api/rosters/sample"),
        "Saves a small roster file to start your own from."),
      tool("ARCADE ROSTERS", rosArcade, "Sets ratings, bats, heads and builds for every player at once."),
      tool("TEAM BUILDER NAMES", rosBuilder, "Changes the names and cities the game's team builder offers."),
      tool("SWAP A UNIVERSITY", rosCollege, "Renames a college and changes its logos and uniforms.")),
    h("input", { type: "file", id: "ros-file", accept: ".json,application/json", hidden: true,
      onchange: rosImportFile }));
}

function rosTeamRow(t) {
  return h("button", { class: "ros-row" + (ros.team === t.t ? " lit" : ""), type: "button", "data-key": "ros-team:" + t.t,
    onclick: () => rosOpenTeam(t.t) },
  h("span", { class: "ros-name" }, t.full), h("span", { class: "ros-meta" }, `${t.short} · ${t.players}`),
  t.from.length ? h("span", { class: "part", title: "Changed by " + t.from.join(", ") }, "CHANGED") : null);
}

// ---- middle: a team -----------------------------------------------------------------------------------------------
function rosTeamPanel() {
  const d = ros.teamData;
  if (!d) return h("section", { class: "panel ros-team" }, h("div", { class: "list-empty" }, "PICK A TEAM"));
  const rows = (list, head) => list.length ? [h("h3", { class: "ros-h" }, head), h("div", { class: "ros-roster" },
    list.map((p) => h("button", { class: "ros-row" + (ros.player === p.i ? " lit" : ""), type: "button",
      "data-key": "ros-player:" + p.i, onclick: () => rosOpenPlayer(p.i) },
    h("span", { class: "ros-pos" }, p.role || p.pos), h("span", { class: "ros-num" }, "#" + p.number),
    h("span", { class: "ros-name" }, `${p.first} ${p.last}`), h("span", { class: "ros-meta" }, `${p.bats}/${p.throws} · ${p.overall}`),
    p.from.length ? h("span", { class: "part", title: "Changed by " + p.from.join(", ") }, "CHANGED") : null)))] : [];
  if (d.free) {
    return h("section", { class: "panel ros-team" }, h("div", { class: "panel-head" },
      h("h2", { class: "panel-h" }, "FREE AGENTS"), h("span", { class: "panel-count" }, String(d.hitters.length))),
    ...rows(d.hitters, "PLAYERS"));
  }
  const field = (id, label, value) => h("div", { class: "field" }, h("label", { for: id }, label),
    h("input", { type: "text", id, value, spellcheck: "false", disabled: id === "ros-short" && d.college ? true : null }));
  const button = (label, onclick, kind, title) => h("button", { class: "btn small " + (kind || "ghost"), type: "button",
    "data-key": "ros-team-btn:" + label, title: title || null, onclick }, label);
  return h("section", { class: "panel ros-team" },
    h("div", { class: "panel-head" }, h("h2", { class: "panel-h" }, d.full.toUpperCase()),
      h("span", { class: "panel-count" }, `${d.pitchers.length} PITCHERS · ${d.hitters.length} HITTERS`)),
    rosFrom(d.from),
    h("form", { class: "ros-names", autocomplete: "off", onsubmit: (ev) => { ev.preventDefault();
      rosPost("/api/rosters/edit", { op: "team", t: d.t, values: { city: $("ros-city").value, name: $("ros-tname").value,
        short: $("ros-short").value } }); } },
    field("ros-city", "City", d.city), field("ros-tname", "Name", d.name), field("ros-short", "Short", d.short),
    h("button", { class: "btn mint small", type: "submit" }, "SAVE NAMES")),
    h("p", { class: "lib-hint" }, d.college ? "A college keeps its short name, because its logos and uniforms are found by it."
      : "The game may find a team's logos and uniforms by its short name, so a new short name can lose them."),
    h("div", { class: "lib-bar" },
      button("AUTO LINEUP", () => rosPost("/api/rosters/edit", { op: "lineup", t: d.t }), null,
        "Makes the team's lineups from its best players when you next Play. " + ros.data.only_here),
      button("ADD A RANDOM HITTER", () => rosPost("/api/rosters/edit", { op: "random", t: d.t, pitcher: false }), null,
        "Adds a made-up position player with a name from the game's own lists."),
      button("ADD A RANDOM PITCHER", () => rosPost("/api/rosters/edit", { op: "random", t: d.t, pitcher: true }), null,
        "Adds a made-up pitcher with a name from the game's own lists."),
      button("EXPORT THIS TEAM", () => rosDownload("/api/rosters/export?teams=" + d.t), null,
        "Saves this team as a roster file."),
      d.edited ? button("PUT BACK THE NAMES AND LINEUPS", () => rosPost("/api/rosters/edit", { op: "forget-team", t: d.t }), null,
        "Takes your name and lineup changes for this team out of the mod.") : null),
    h("p", { class: "lib-hint" }, "AUTO LINEUP: " + ros.data.only_here),
    d.auto_lineup ? h("p", { class: "lib-hint" }, "Its lineups are made from the best players when you next Play.") : null,
    ...rows(d.pitchers, "PITCHERS"), ...rows(d.hitters, "POSITION PLAYERS"));
}

// ---- right: a player ----------------------------------------------------------------------------------------------
function rosNumber(id, label, value, max) {
  return h("div", { class: "field ros-n" }, h("label", { for: id }, label),
    h("input", { type: "number", id, min: "0", max: String(max), value: String(value) }));
}

function rosSelect(id, label, value, options) {
  return h("div", { class: "field ros-n" }, h("label", { for: id }, label), h("select", { id },
    options.map((o) => h("option", { value: o, selected: o === value ? true : null }, o))));
}

const rosVal = (id) => parseInt($(id).value, 10);

/** A gear slot: the equipment list's items by number and name, or a number box when the list has none. */
function rosGear(key, label, value, items) {
  if (!items.length) return rosNumber("ros-g-" + key, label, value, key === "bat" ? 65535 : 255);
  const known = items.some(([n]) => n === value);
  return h("div", { class: "field ros-n" }, h("label", { for: "ros-g-" + key }, label), h("select", { id: "ros-g-" + key },
    known ? null : h("option", { value: String(value), selected: true }, `${value} · not in the list`),
    items.map(([n, name]) => h("option", { value: String(n), selected: n === value ? true : null }, `${n} · ${name}`))));
}

function rosPlayerPanel() {
  const p = ros.playerData;
  if (!p) return h("aside", { class: "panel ros-player" }, h("div", { class: "list-empty" }, "PICK A PLAYER"));
  const tabs = h("div", { class: "pick-tabs" }, [["player", "PLAYER"], ["ratings", "RATINGS"], ["gear", "GEAR"],
    ["face", "FACE"]].map(([key, label]) => h("button", { class: "pill small" + (ros.tab === key ? " active" : ""),
    type: "button", "data-key": "ros-tab:" + key, onclick: () => { ros.tab = key; rosRender(); } }, label)));
  const save = (values) => rosPost("/api/rosters/edit", { op: "player", i: p.i, values });
  let body;
  if (ros.tab === "ratings") {
    body = h("form", { class: "ros-grid", onsubmit: (ev) => { ev.preventDefault();
      const ratings = {};
      for (const [key] of ROS_RATINGS) ratings[key] = rosVal("ros-r-" + key);
      save({ overall: rosVal("ros-overall"), ratings }); } },
    rosNumber("ros-overall", "Overall", p.overall, 125),
    ROS_RATINGS.map(([key, label]) => rosNumber("ros-r-" + key, label, p.ratings[key], 125)),
    h("button", { class: "btn mint small", type: "submit" }, "SAVE RATINGS"));
  } else if (ros.tab === "gear") {
    body = h("form", { class: "ros-grid", onsubmit: (ev) => { ev.preventDefault();
      const gear = {};
      for (const [key] of ROS_GEAR) gear[key] = rosVal("ros-g-" + key);
      save({ gear }); } },
    h("p", { class: "lib-hint ros-wide" }, "Items from the game's equipment list, by number and name; 0 is the plain one."),
    ROS_GEAR.map(([key, label]) => rosGear(key, label, p.gear[key], (p.gear_names || {})[key] || [])),
    h("button", { class: "btn mint small", type: "submit" }, "SAVE GEAR"));
  } else if (ros.tab === "face") {
    body = rosFacePanel(p);
  } else {
    const teams = (ros.data ? ros.data.teams : []).filter((t) => t.t !== p.team);
    body = h("form", { class: "ros-grid", onsubmit: (ev) => { ev.preventDefault();
      save({ first: $("ros-first").value, last: $("ros-last").value, pos: $("ros-pos").value, number: rosVal("ros-number"),
        bats: $("ros-bats").value, throws: $("ros-throws").value, height: rosVal("ros-height") }); } },
    h("div", { class: "field ros-wide" }, h("label", { for: "ros-first" }, "First name"),
      h("input", { type: "text", id: "ros-first", value: p.first, spellcheck: "false", maxlength: "15" })),
    h("div", { class: "field ros-wide" }, h("label", { for: "ros-last" }, "Last name"),
      h("input", { type: "text", id: "ros-last", value: p.last, spellcheck: "false", maxlength: "15" })),
    !p.can_rename ? null : h("button", { class: "btn ghost small", type: "button", "data-key": "ros-random-name",
      title: "Fills in a name from the game's own name lists; SAVE PLAYER keeps it.",
      onclick: async () => { const n = await rosGet("/api/rosters/random-name");
        if (n) { $("ros-first").value = n.first; $("ros-last").value = n.last; } } }, "RANDOM NAME"),
    rosSelect("ros-pos", "Position", p.pos, p.pos === "P" ? ["P"] : ROS_POSITIONS.slice(1)),
    rosNumber("ros-number", "Number", p.number, 99),
    rosSelect("ros-bats", "Bats", p.bats, ["R", "L", "S"]), rosSelect("ros-throws", "Throws", p.throws, ["R", "L"]),
    rosNumber("ros-height", "Height (inches)", p.height, 90),
    h("button", { class: "btn mint small", type: "submit" }, "SAVE PLAYER"),
    h("div", { class: "ros-move ros-wide" }, h("label", { for: "ros-move" }, "MOVE TO"),
      h("select", { id: "ros-move" }, p.team !== 255 ? h("option", { value: "free" }, "Free agency (this manager only)") : null,
        teams.map((t) => h("option", { value: String(t.t) }, t.full))),
      h("button", { class: "btn ghost small", type: "button", "data-key": "ros-move-go",
        onclick: () => { const v = $("ros-move").value;
          rosPost("/api/rosters/edit", { op: "move", i: p.i, to: v === "free" ? "free" : parseInt(v, 10) }); } }, "MOVE"),
      h("p", { class: "lib-hint ros-wide" }, "Free agency, and any change to a free agent: " + ros.data.only_here)));
  }
  return h("aside", { class: "panel ros-player" },
    h("div", { class: "panel-head" }, h("h2", { class: "panel-h" }, `${p.first} ${p.last}`.toUpperCase()),
      h("span", { class: "panel-count" }, `${p.pos} · #${p.number} · ${p.overall}`)),
    h("p", { class: "lib-hint" }, p.team_name + (p.own_id ? "" : " · no id of his own, so he is found by his name")),
    rosFrom(p.from), tabs, body,
    p.edited ? h("button", { class: "btn ghost small", type: "button", "data-key": "ros-forget-player",
      title: "Takes your changes to this player out of the mod.",
      onclick: () => rosPost("/api/rosters/edit", { op: "forget-player", i: p.i }) }, "PUT BACK AS HE WAS") : null);
}

function rosFacePanel(p) {
  if (p.built_face) return h("p", { class: "lib-hint" }, "This player has a built face, so there is no face picture.");
  if (!p.faces.length) return h("p", { class: "lib-hint" }, "The game has no face picture under this player's name.");
  return h("div", {}, p.faces.map((f) => rosPicture(f.pack, f.name, f.folder)));
}

// ---- pictures -----------------------------------------------------------------------------------------------------
const rosPicUrl = (pack, name, original) => `/api/rosters/picture?pack=${encodeURIComponent(pack)}&name=${encodeURIComponent(name)}`
  + (original ? "&original=1" : "") + "&t=" + Date.now();

function rosPicture(pack, name, label) {
  const img = h("img", { class: "ros-pic", alt: label || name, src: rosPicUrl(pack, name) });
  img.addEventListener("error", () => { img.replaceWith(h("p", { class: "lib-hint" }, "This picture can't be shown.")); });
  const input = h("input", { type: "file", accept: ".png,image/png", hidden: true,
    onchange: async (ev) => {
      const file = ev.target.files[0];
      ev.target.value = "";
      if (!file) return;
      if (file.size > 16 * 1024 * 1024) { toast("The picture is over 16 MB.", true); return; }
      const bytes = new Uint8Array(await file.arrayBuffer());
      let bin = "";
      for (let k = 0; k < bytes.length; k += 0x8000) bin += String.fromCharCode(...bytes.subarray(k, k + 0x8000));
      await rosPost("/api/rosters/picture", { pack, name, png: btoa(bin) });
    } });
  return h("div", { class: "ros-picture" }, h("p", { class: "ros-meta" }, label || name), img,
    h("div", { class: "lib-bar" },
      h("button", { class: "btn ghost small", type: "button", onclick: () => rosDownloadUrl(rosPicUrl(pack, name), name + ".png") },
        "EXPORT PNG"),
      h("button", { class: "btn mint small", type: "button", onclick: () => input.click(),
        title: "Saves your picture in the mod your changes go into; Play puts it in the game." }, "REPLACE WITH PNG"),
      h("button", { class: "btn ghost small", type: "button",
        onclick: () => rosPost("/api/rosters/picture/forget", { pack, name }),
        title: "Takes your picture for this out of the mod." }, "PUT BACK THE ORIGINAL")), input);
}

// ---- files --------------------------------------------------------------------------------------------------------
function rosDownloadUrl(url, name) {
  const a = h("a", { href: url, download: name || "" });
  document.body.append(a);
  a.click();
  a.remove();
}
const rosDownload = (url) => rosDownloadUrl(url);

function rosImport() { $("ros-file").click(); }

async function rosImportFile(ev) {
  const file = ev.target.files[0];
  ev.target.value = "";
  if (!file) return;
  if (file.size > 8 * 1024 * 1024) { toast("That roster file is over 8 MB.", true); return; }
  const data = await rosPost("/api/rosters/import", { name: file.name, text: await file.text() }, false);
  if (data) noticeDialog("ROSTER FILE ADDED", [data.message].concat(data.notes || []));
}

// ---- tools --------------------------------------------------------------------------------------------------------
function rosArcade() {
  const d = ros.data, a = d.arcade || {};
  const num = (id, label, value, max) => h("div", { class: "field ros-n" }, h("label", { for: id }, label),
    h("input", { type: "number", id, min: "0", max: String(max), value: value === undefined || value === null ? "" : String(value),
      placeholder: "as it is" }));
  const body = h("div", { class: "ros-grid" },
    h("p", { class: "modal-text ros-wide" }, "These go on every player when you next Play; leave a box empty to keep what players have."),
    h("p", { class: "modal-text ros-wide" }, "Arcade Rosters work in this manager only."),
    rosSelect("ar-teams", "Players", a.teams === "mlb" ? "MLB teams only" : "Every team",
      ["Every team", "MLB teams only"]),
    ...d.rating_groups.map((g) => num("ar-" + g, g[0].toUpperCase() + g.slice(1), (a.ratings || {})[g], 125)),
    num("ar-overall", "Overall", a.overall, 125),
    h("div", { class: "field ros-n" }, h("label", { for: "ar-bat" }, "Bats"), h("select", { id: "ar-bat" },
      h("option", { value: "" }, "Leave the bats as they are"),
      d.aluminum.map((b) => h("option", { value: String(b.style), selected: a.bat === b.style ? true : null }, "Aluminum: " + b.name)))),
    num("ar-head", "Head size (127 is normal)", a.head, 255),
    h("div", { class: "field ros-n" }, h("label", { for: "ar-body" }, "Builds"), h("select", { id: "ar-body" },
      Object.entries(ROS_BODIES).map(([key, [label]]) => h("option", { value: key,
        selected: key === "" && !a.body ? true : null }, label)))));
  dialog("ARCADE ROSTERS", [body], [
    { label: "SAVE", kind: "mint", submit: true },
    { label: "TAKE THEM OFF", onclick: async (close) => { close(); await rosPost("/api/rosters/edit", { op: "arcade", values: null }); } },
    { label: "CANCEL", onclick: (close) => close() }],
  async () => {
    const values = { teams: $("ar-teams").value === "MLB teams only" ? "mlb" : "all", ratings: {} };
    const read = (id) => ($(id).value === "" ? null : parseInt($(id).value, 10));
    for (const g of d.rating_groups) if (read("ar-" + g) !== null) values.ratings[g] = read("ar-" + g);
    if (read("ar-overall") !== null) values.overall = read("ar-overall");
    if ($("ar-bat").value) values.bat = parseInt($("ar-bat").value, 10);
    if (read("ar-head") !== null) values.head = read("ar-head");
    const shape = ROS_BODIES[$("ar-body").value][1];
    if (shape) values.body = shape; else if (a.body) values.body = a.body;
    modalClose();
    await rosPost("/api/rosters/edit", { op: "arcade", values });
  });
}

async function rosBuilder() {
  const data = await rosGet("/api/rosters/builder-names");
  if (!data) return;
  const area = (id, rows) => h("textarea", { id, rows: "12", spellcheck: "false" }, rows.map((r) => r[0]).join("\n"));
  const from = (x) => (x.from ? ` (from ${x.from})` : "");
  dialog("TEAM BUILDER NAMES", [
    h("p", { class: "modal-text" }, "One per line, in the same order; the game's announcers may not say a name you make up."),
    h("div", { class: "ros-two" },
      h("div", { class: "field" }, h("label", { for: "tb-names" }, "NAMES" + from(data.names)), area("tb-names", data.names.rows)),
      h("div", { class: "field" }, h("label", { for: "tb-cities" }, "CITIES" + from(data.cities)), area("tb-cities", data.cities.rows)))],
  [{ label: "SAVE NAMES", kind: "mint", onclick: async (close) => {
    const res = await rosPost("/api/rosters/builder-names", { kind: "names", texts: $("tb-names").value.split(/\r?\n/) });
    if (res) close(); } },
  { label: "SAVE CITIES", kind: "mint", onclick: async (close) => {
    const res = await rosPost("/api/rosters/builder-names", { kind: "cities", texts: $("tb-cities").value.split(/\r?\n/) });
    if (res) close(); } },
  { label: "CANCEL", onclick: (close) => close() }]);
}

async function rosCollege() {
  const data = await rosGet("/api/rosters/colleges");
  if (!data) return;
  if (!data.colleges.length) { noticeDialog("SWAP A UNIVERSITY", ["The game has no colleges the manager can find."]); return; }
  const pickBox = h("div", {});
  const select = h("select", { id: "cs-pick", onchange: () => show() },
    data.colleges.map((c) => h("option", { value: String(c.t) }, c.full)));
  async function show() {
    const c = data.colleges.find((x) => String(x.t) === select.value);
    const uniforms = h("div", {});
    pickBox.replaceChildren(
      h("form", { class: "ros-names", onsubmit: (ev) => { ev.preventDefault();
        rosPost("/api/rosters/edit", { op: "team", t: c.t, values: { city: $("cs-city").value, name: $("cs-name").value } }); } },
      h("div", { class: "field" }, h("label", { for: "cs-city" }, "School"), h("input", { type: "text", id: "cs-city", value: c.city })),
      h("div", { class: "field" }, h("label", { for: "cs-name" }, "Team name"), h("input", { type: "text", id: "cs-name", value: c.name })),
      h("button", { class: "btn mint small", type: "submit" }, "SAVE NAMES")),
      h("p", { class: "modal-text" }, `It keeps its short name ${c.short} and its ballpark.`),
      h("h3", { class: "ros-h" }, "LOGOS"),
      h("div", { class: "ros-pics" }, c.logos.map(([pack, name]) => rosPicture(pack, name, name))),
      h("h3", { class: "ros-h" }, "UNIFORMS"),
      window.openTexturesPack ? h("div", { class: "lib-bar" }, c.uniforms.map((pack) => h("button", {
        class: "btn mint small", type: "button", title: "Opens this uniform pack on the TEXTURES screen.",
        onclick: () => { modalClose(); window.openTexturesPack(pack); } },
      "OPEN ON TEXTURES: " + pack.split("/").slice(-2).join(" ")))) : null,
      h("div", { class: "lib-bar" }, c.uniforms.map((pack) => h("button", { class: "btn ghost small", type: "button",
        onclick: async () => {
          const list = await rosGet("/api/rosters/pictures?pack=" + encodeURIComponent(pack));
          if (list) uniforms.replaceChildren(h("p", { class: "ros-meta" }, pack),
            h("div", { class: "ros-pics" }, list.pictures.filter((x) => x.can_change).map((x) => rosPicture(pack, x.name, x.name))));
        } }, pack.split("/").slice(-2).join(" ")))), uniforms);
  }
  dialog("SWAP A UNIVERSITY", [h("div", { class: "field" }, h("label", { for: "cs-pick" }, "College"), select), pickBox],
    [{ label: "CLOSE", onclick: (close) => close() }]);
  show();
}

// ---- the screen ---------------------------------------------------------------------------------------------------
function rosRender() {
  const root = rosRoot();
  if (!root) return;
  if (!ros.data) { root.replaceChildren(h("div", { class: "list-empty" }, "READING THE ROSTERS …")); return; }
  replaceKeyed(root, [h("div", { class: "ros-layout" }, rosTeamsPanel(), rosTeamPanel(), rosPlayerPanel())]);
}

async function rosShow() {
  if (location.hash !== "#rosters") return;
  rosRender();
  await rosReload();
}

SCREENS.push("rosters");
window.addEventListener("hashchange", rosShow);
route();
rosShow();
