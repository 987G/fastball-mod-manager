/* The progress bar of a long job (state.session.progress, app/progress.py): what it is doing, a bar, "57 of 134 MB" and
 * the time left. JobProgress.make(label) gives {el, update(progress)}: put `el` in the page once and call update() on
 * every poll. It only changes words and widths, never the elements, so keyboard focus and screen readers stay put.
 * The parts that need no page run under Node in tests/test_progress_js.py. */
(function () {
  const UNIT = /\s*\((MB|GB)\)\s*$/;   // app/progress.py's megabytes() ends the text with it

  /** One amount: whole numbers with thousands commas; a small total in MB keeps one decimal. */
  const amount = (n, total, unit) => (unit && total < 10 ? n.toFixed(1)
    : Math.floor(n).toLocaleString("en-US"));

  /** "about 4 minutes left"; "" when it is not known (null) or nothing is left. */
  function timeLeft(seconds) {
    if (typeof seconds !== "number" || !(seconds > 0)) return "";
    if (seconds < 60) return "less than a minute left";
    const minutes = Math.round(seconds / 60);
    const part = (n, word) => `${n} ${word}${n === 1 ? "" : "s"}`;
    if (minutes < 60) return `about ${part(minutes, "minute")} left`;
    const all = Math.round(minutes / 5) * 5, rest = all % 60;   // an hour or more: to the nearest 5 minutes
    return `about ${part(Math.floor(all / 60), "hour")}${rest ? " " + part(rest, "minute") : ""} left`;
  }

  /** What the bar shows for one session.progress (null: the job has not said anything yet):
   *  {title, text, count, left, part: 0..1 or null without a count, done, total, spoken}. */
  function view(p, label) {
    const named = p && p.title ? p.title : label || "Working";
    const title = p && p.title && p.steps > 1 ? `Step ${p.step} of ${p.steps}: ${named}` : named;
    const raw = (p && p.text) || "Getting ready", unit = (UNIT.exec(raw) || [])[1] || "";
    const counted = !!p && typeof p.done === "number" && p.total > 0;
    const out = { title, text: counted ? raw.replace(UNIT, "") : raw, count: "", left: "", part: null, done: null, total: null };
    if (counted) {
      out.total = p.total;
      out.done = Math.min(Math.max(p.done, 0), p.total);
      out.part = out.done / out.total;
      const total = unit && p.total < 10 ? p.total.toFixed(1) : Math.round(p.total).toLocaleString("en-US");
      out.count = `${out.part === 1 ? total : amount(out.done, p.total, unit)} of ${total}${unit ? " " + unit : ""}`;
      out.left = timeLeft(p.left);
    }
    out.spoken = [out.count, out.left].filter(Boolean).join(", ") || out.text;
    return out;
  }

  const put = (el, text) => { if (el.textContent !== text) el.textContent = text; };

  /** A bar for the page. `label` names the job until its first step has a name. */
  function make(label) {
    const title = h("p", { class: "job-title", role: "status" });   // a new step is read out, the counts are not
    const text = h("p", { class: "job-text" }), count = h("p", { class: "job-count" });
    const fill = h("div", { class: "job-fill" });
    const bar = h("div", { class: "job-bar", role: "progressbar", "aria-valuemin": "0" }, fill);
    function update(progress) {
      const v = view(progress, label), known = v.part !== null;
      put(title, v.title);
      put(text, v.text);
      put(count, [v.count, v.left].filter(Boolean).join(" · "));
      bar.setAttribute("aria-label", v.title);
      bar.setAttribute("aria-valuetext", v.spoken);
      bar.classList.toggle("moving", !known);
      fill.style.width = known ? (v.part * 100).toFixed(1) + "%" : "";
      if (known) {
        bar.setAttribute("aria-valuemax", String(v.total));
        bar.setAttribute("aria-valuenow", String(v.done));
      } else {   // no value: a screen reader says that it is busy, never a percentage
        bar.removeAttribute("aria-valuemax");
        bar.removeAttribute("aria-valuenow");
      }
    }
    update(null);
    return { el: h("div", { class: "job" }, title, text, bar, count), update };
  }

  window.JobProgress = { timeLeft, view, make };
})();
