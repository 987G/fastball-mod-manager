/* UPDATE EVERYTHING, the parts that need no page: what the line on HOME says (state.update_all, app/updateall.py), and
 * what its question lists; and the same for GO BACK TO FASTBALL (state.go_back). app.js draws them;
 * tests/test_updateview_js.py runs these under Node. */
(function () {
  /** Fastball as players know it: "0.3.0", not the build "0.3.0+1a2b3c4". */
  const version = (v) => String(v).split("+")[0];

  /** The last run's failure or what the manager said about it at start, when the status line still holds that. */
  function unfinished(session) {
    const text = (session && session.message) || "";
    if (session && session.status === "error" && (/^(Updating|Building|Going back) .*? stopped: /.test(text)
        || /^The update\b.*? (could not go on|did not start)\b/.test(text))) return text;
    return "";
  }

  /** HOME's line: {text, warn: what went wrong or has to be done first, or ""}. `n` is state.newer_release. */
  function line(u, n, session) {
    const failed = u.resume ? unfinished(session) : "";
    const cannot = u.cannot && !failed.includes(u.cannot) ? u.cannot : "";
    let text;
    if (u.back && u.resume) {
      text = `Going back to Fastball ${u.back} is not finished${failed ? "." : "; FINISH GOING BACK does the rest."}`;
    } else if (failed) text = "The update is not finished.";
    else if (u.resume) text = "An update was begun and is not finished; GO ON UPDATING does the rest.";
    else if (n) text = `Release ${n.release} is out` + (n.fastball_changed ? ` and needs Fastball ${version(n.fastball)}.` : ".");
    else text = "Your mods need another version of Fastball than the one you have.";
    return { text, warn: [failed, cannot].filter(Boolean).join(" ") };
  }

  /** The same as line() for state.go_back: Fastball is newer than any release's mods. A failure in any of the steps shows:
   *  one that is still held here left nothing to finish, or state.update_all would have it. */
  function back(b, session) {
    const failed = unfinished(session), cannot = b.cannot && !failed.includes(b.cannot) ? b.cannot : "";
    const text = b.unfinished
      ? `Going back to Fastball ${b.version} is not finished; GO BACK TO FASTBALL ${b.version} does the rest.`
      : b.needed
      ? `Your mods need Fastball ${b.version}, and you have the newer ${b.have}, so PLAY cannot build the game with them.`
      : b.split
      ? `Your Setup folder has Fastball ${b.split[0]} and your game was built with ${b.split[1]}; going back puts both on `
        + `${b.version}, and Fastball's own window can finish the update instead.`
      : `You have Fastball ${b.have}. Mods that change the game's code need ${b.version}, so PLAY does not start with one `
        + "of them on; without them you can keep the version you have.";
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

  /** The question before GO BACK TO FASTBALL, as question(). `b` is state.go_back; `copied`: whether the manager backs
   *  up the saves by itself. */
  function backQuestion(b, n, copied) {
    const q = question(b.steps, n);
    const steps = q.steps.map(([what, how]) => (what !== "Fastball" ? [what, how] : [what,
      (b.download ? `Downloads Fastball ${b.version}, puts it in your Setup folder in place of ${b.have} and builds the game `
        + "again with it." : `Builds the game again with Fastball ${b.version}, which is in your Setup folder already.`)
      + " This can take 10 to 20 minutes."]));
    return { intro: steps.length > 1 ? "This is what happens, in this order:" : "This is what happens:", steps,
      outro: "Close the game and Fastball's window first. Your saves, settings and mod choices stay as they are.",
      saves: `It is not known whether Fastball ${b.version} opens every save you made with ${b.have}` + (copied
        ? ". The manager copies your saves first, and RESTORE A BACKUP in SETTINGS puts that copy back."
        : ": BACK UP PROFILE in SETTINGS keeps a copy of them."),
      after: "Fastball's own window will offer the newer version again; updating there undoes this." };
  }

  window.UpdateView = { unfinished, line, question, version, back, backQuestion };
})();
