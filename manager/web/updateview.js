/* UPDATE EVERYTHING, the parts that need no page: what the line on HOME says (state.update_all, app/updateall.py), and
 * what its question lists. app.js draws them; tests/test_updateview_js.py runs these under Node. */
(function () {
  /** Fastball as players know it: "0.3.0", not the build "0.3.0+1a2b3c4". */
  const version = (v) => String(v).split("+")[0];

  /** The last run's failure or what the manager said about it at start, when the status line still holds that. */
  function unfinished(session) {
    const text = (session && session.message) || "";
    if (session && session.status === "error" && (/^(Updating|Building) .*? stopped: /.test(text)
        || /^The update\b.*? (could not go on|did not start)\b/.test(text))) return text;
    return "";
  }

  /** HOME's line: {text, warn: what went wrong or has to be done first, or ""}. `n` is state.newer_release. */
  function line(u, n, session) {
    const failed = u.resume ? unfinished(session) : "";
    const cannot = u.cannot && !failed.includes(u.cannot) ? u.cannot : "";
    let text;
    if (failed) text = "The update is not finished.";
    else if (u.resume) text = "An update was begun and is not finished; GO ON UPDATING does the rest.";
    else if (n) text = `Release ${n.release} is out` + (n.fastball_changed ? ` and needs Fastball ${version(n.fastball)}.` : ".");
    else text = "Your mods need another version of Fastball than the one you have.";
    return { text, warn: [failed, cannot].filter(Boolean).join(" ") };
  }

  /** The question before UPDATE EVERYTHING: {intro, steps: [[what, how]], outro}, only the steps that will run. */
  function question(steps, n) {
    const more = steps.length > 1;
    const says = {
      manager: ["The manager", `Downloads ${n ? "release " + n.release : "the new release"} and puts it in place. The manager `
        + `closes and opens again by itself${more ? ", then goes on with the rest" : ""}.`],
      fastball: ["Fastball", "Downloads the version your mods need and builds the game again with it. This can take 10 to 20 minutes."],
      mods: ["Your mods", "Downloads the new versions of the mods you have."],
      build: ["The game with your mods", "Builds it again, which takes a few minutes."],
    };
    const listed = steps.filter((s) => says[s]).map((s) => says[s]);
    const close = steps.some((s) => s !== "manager") ? "Close the game and Fastball's window first. " : "";
    return { intro: listed.length > 1 ? "This updates, in this order:" : "This updates:", steps: listed,
      outro: close + "Your saves, settings and mod choices stay as they are." };
  }

  window.UpdateView = { unfinished, line, question, version };
})();
