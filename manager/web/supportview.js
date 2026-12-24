/* SETTINGS > SAVE BACKUPS and REPORT A PROBLEM, the words that need no page. support.js draws them;
 * tests/test_supportview_js.py runs these under Node. */
(function () {
  /** 17 MB, 240 KB; never 0 for something. */
  function size(bytes) {
    if (bytes >= 1e6) return `${Math.round(bytes / 1e6).toLocaleString("en-US")} MB`;
    return bytes ? `${Math.max(1, Math.round(bytes / 1e3))} KB` : "empty";
  }
  /** "23 December 2026, 04:38", in the PC's own time. */
  function date(seconds) {
    const d = new Date(seconds * 1000), two = (n) => String(n).padStart(2, "0");
    const months = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October",
      "November", "December"];
    return `${d.getDate()} ${months[d.getMonth()]} ${d.getFullYear()}, ${two(d.getHours())}:${two(d.getMinutes())}`;
  }
  /** The line under SAVE BACKUPS (state.saves). */
  function last(saves) {
    if (!saves) return "";
    if (saves.last) return `The last one was made on ${date(saves.last.when)}${saves.last.why ? ", " + saves.last.why : ""}.`;
    return saves.auto ? "None has been made yet." : "None has been made.";
  }
  /** One backup in the list: [its date, what it is]. */
  function backup(b) {
    const from = b.yours ? "Made with BACK UP PROFILE" : "Made by itself" + (b.why ? ", " + b.why : "");
    return [date(b.when), `${from} · ${size(b.size)}`];
  }
  window.SupportView = { size, date, last, backup };
})();
