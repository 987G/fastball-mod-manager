/* CODE MODS, the parts that need no page: which code mods go in the main list and which under CAN'T RUN HERE,
 * the "N OF M ON" count, and what a row says. app.js draws them; tests/test_codeview_js.py runs these under Node. */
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

  /** A row's words: its readable name, "in <mod>" only where the heading above it is not its mod (always in the
   *  CAN'T RUN HERE section, which has no headings), its own description or nothing, and its version line only when
   *  there is one (the server sends none when nothing is wrong). */
  function rowWords(s, inCant) {
    return {
      name: s.label || s.name,
      by: inCant || s.by_mod ? "in " + s.mod_name : null,
      desc: s.description || null,
      reason: s.reason ? { text: s.reason, warn: !!s.problem } : null,
    };
  }

  /** Whether a code mod matches the search box (its readable name and its raw name both count). */
  function matches(s, q) {
    return [s.label, s.name, s.description, s.mod_name, s.group, ...(s.tags || [])]
      .some((t) => String(t || "").toLowerCase().includes(q));
  }

  window.CodeView = { CANT_RUN_MOD, split, countText, cantTitle, rowWords, matches };
})();
