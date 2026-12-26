/* CODE MODS, the parts that need no page: which code mods go in the main list and which under CAN'T RUN HERE,
 * the "N OF M ON" count, one section per mod (its summary, whether it is open, its ALL ON / ALL OFF), and what a
 * row says. app.js draws them; tests/test_codeview_js.py runs these under Node. */
(function () {
  /** What MODS and HOME say instead of a switch for a mod whose every code mod can't run here (state code_cant_run). */
  const CANT_RUN_MOD = "None of its code mods can run here now.";

  /** {main, cant}: a code mod the manager leaves out of every build (it has a problem) goes under CAN'T RUN HERE. */
  function split(sets) {
    return { main: sets.filter((s) => !s.problem), cant: sets.filter((s) => !!s.problem) };
  }

  /** "N OF M ON" over the code mods that can run; "" when there are none. */
  function countText(sets) {
    const main = split(sets).main;
    return main.length ? `${main.filter((s) => s.on).length} OF ${main.length} ON` : "";
  }

  const cantTitle = (n) => `CAN'T RUN HERE (${n})`;

  /** One section per mod, in the order the sets come (mod order): {id, name, sets, total, on, modOn}. */
  function sections(sets) {
    const byMod = new Map();
    for (const s of sets) {
      if (!byMod.has(s.mod)) byMod.set(s.mod, { id: s.mod, name: s.mod_name, sets: [] });
      byMod.get(s.mod).sets.push(s);
    }
    return [...byMod.values()].map((sec) => Object.assign(sec, {
      total: sec.sets.length, on: sec.sets.filter((s) => s.on).length, modOn: sec.sets.some((s) => s.mod_on),
    }));
  }

  /** A section header's summary: "13 code mods · 13 on", or that its mod is off (then none of them runs). */
  function summary(sec) {
    const n = `${sec.total} code mod${sec.total === 1 ? "" : "s"}`;
    return sec.modOn ? `${n} · ${sec.on} on` : `${n} · its mod is off`;
  }

  /** A section's rows in runs of one group: {group, sets}; group is null where it is the mod's own name (most mods),
   *  so a heading shows only for a mod whose file sorts its code mods into groups of its own (#group lines). */
  function subgroups(sec, rows) {
    const out = [];
    for (const s of rows || sec.sets) {
      const group = s.group && s.group !== sec.name ? s.group : null;
      const last = out[out.length - 1];
      if (last && last.group === group) last.sets.push(s);
      else out.push({ group, sets: [s] });
    }
    return out;
  }

  /** The sections to draw for a search: every one when the box is empty; else only those with a matching row, each
   *  with only its matching rows. [{sec, rows}] */
  function visible(secs, q) {
    if (!q) return secs.map((sec) => ({ sec, rows: sec.sets }));
    return secs.map((sec) => ({ sec, rows: sec.sets.filter((s) => matches(s, q)) })).filter((v) => v.rows.length);
  }

  /** Whether a section is open: the ones the player opened (remembered), or while searching every section with a
   *  match except the ones closed during this search. */
  function isOpen(id, open, q, shut) {
    return q ? !shut.has(id) : open.has(id);
  }

  /** The remembered open sections from storage text (a JSON list of mod ids); none when it is missing or unreadable. */
  function readOpen(text) {
    try {
      const list = JSON.parse(text || "[]");
      return new Set(Array.isArray(list) ? list.filter((x) => typeof x === "string") : []);
    } catch (err) {
      return new Set();
    }
  }

  /** The section's ALL ON / ALL OFF: ALL ON while any of its switches is off, else ALL OFF; targets are the code mods
   *  it switches. null when none of its switches can be changed here (left out of the build, or held by a
   *  preset or its own mod). */
  function bulk(sec) {
    const free = sec.sets.filter((s) => !s.problem && !s.set_by && !s.kept_off);
    if (!free.length) return null;
    const on = free.some((s) => !s.switch);
    return { on, label: on ? "ALL ON" : "ALL OFF", targets: free.filter((s) => !!s.switch !== on) };
  }

  /** A row's words: its readable name, "in <mod>" only in the CAN'T RUN HERE section (it has no mod sections), its
   *  description (its own #: line or the manager's note) or nothing, and its version line only when there is one (the
   *  server sends none when nothing is wrong). */
  function rowWords(s, inCant) {
    return {
      name: s.label || s.name,
      by: inCant ? "in " + s.mod_name : null,
      desc: s.description || null,
      reason: s.reason ? { text: s.reason, warn: !!s.problem } : null,
    };
  }

  /** The section header's own switch: the whole mod on or off, as its switch on MODS does. null when the mod list
   *  doesn't have it, or its code can't run here (MODS shows no switch for that either). */
  function modSwitch(sec, mods) {
    const mod = (mods || []).find((m) => m.id === sec.id);
    if (!mod || mod.code_cant_run) return null;
    const on = !!sec.modOn;   // from the code mods' own data, so it redraws with them
    return { id: mod.id, on, label: on ? "ON" : "OFF",
      title: `${mod.name} is ${on ? "on" : "off"}: click to switch the whole mod ${on ? "off" : "on"}.` };
  }

  /** Whether a code mod matches the search box (its readable name and its raw name both count). */
  function matches(s, q) {
    return [s.label, s.name, s.description, s.mod_name, s.group, ...(s.tags || [])]
      .some((t) => String(t || "").toLowerCase().includes(q));
  }

  window.CodeView = { CANT_RUN_MOD, split, countText, cantTitle, sections, summary, subgroups, visible, isOpen,
    readOpen, bulk, modSwitch, rowWords, matches };
})();
