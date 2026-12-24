"use strict";
/* REPORT A PROBLEM (app/report.py) and SETTINGS > SAVE BACKUPS (app/savebackups.py). Loaded after app.js, whose dialog,
 * api and state it uses. */

const para = (text) => h("p", { class: "modal-text" }, text);

// ---- REPORT A PROBLEM ------------------------------------------------------------------
/** Two steps: save the file (after a look inside), then open GitHub's page. The manager sends nothing. */
async function reportProblem() {
  const list = h("div", { class: "report-list" }, para("Gathering the files …"));
  const text = h("pre", { class: "report-text", tabindex: "0", hidden: true });
  const said = h("div", { class: "form-msg", role: "status" }), page = h("div", { class: "form-msg", role: "status" });
  let id = null, shown = null;
  const save = h("button", { class: "btn mint", type: "button", "data-key": "report:save", disabled: true, onclick: async () => {
    save.disabled = true;
    const res = await api("/api/report/save", { id });
    save.disabled = false;
    said.className = "form-msg " + (res.ok ? "ok" : "bad");
    said.textContent = res.ok ? "Saved as " + res.data.path : res.data.error || "The report could not be saved.";
  } }, "SAVE REPORT FILE");
  const github = h("button", { class: "btn ghost", type: "button", "data-key": "report:page", onclick: async () => {
    const res = await api("/api/report/page", {});
    page.className = "form-msg" + (res.ok ? "" : " bad");
    page.textContent = res.ok ? "" : res.data.error || "The page could not be opened.";
  } }, "OPEN GITHUB");
  dialog("REPORT A PROBLEM", [
    para("The manager sends nothing by itself. It makes one file with its logs and the game's, and you decide who gets it."),
    h("h4", {}, "1. SAVE THE FILE"),
    para("Your name in Windows, your PC's name, what you typed in the game, and e-mail and network addresses are taken out. Names of mods and folders can still be in it, so read it before you post it: press a file to see it."),
    list, text, h("div", { class: "row-actions" }, save), said,
    h("h4", {}, "2. SAY WHAT HAPPENED"),
    para("This opens a new report on GitHub in your browser; write what went wrong and drag the file into it. You can also send the file on Discord."),
    h("div", { class: "row-actions" }, github), page],
  [{ label: "CLOSE", onclick: (close) => close() }]);
  const res = await api("/api/report/make", {});
  if (!list.isConnected) return;   // closed meanwhile
  if (!res.ok) { list.replaceChildren(para(res.data.error || "The report could not be made.")); return; }
  id = res.data.id;
  save.disabled = false;
  list.replaceChildren(...res.data.files.map((f) => {
    const row = h("button", { class: "report-file", type: "button", "aria-expanded": "false", onclick: async () => {
      for (const other of list.children) other.setAttribute("aria-expanded", "false");
      if (shown === f.name) { shown = null; text.hidden = true; return; }
      shown = f.name;
      row.setAttribute("aria-expanded", "true");
      const got = await api(`/api/report/file?id=${id}&name=${encodeURIComponent(f.name)}`);
      if (shown !== f.name) return;
      text.textContent = got.ok ? got.data.text : got.data.error || "The file could not be shown.";
      text.hidden = false;
      text.scrollTop = 0;
    } }, h("span", {}, f.name), h("span", {}, f.about), h("span", {}, SupportView.size(f.size)));
    return row;
  }));
  save.focus();
}
$("report").addEventListener("click", reportProblem);

// ---- SETTINGS > SAVE BACKUPS ---------------------------------------------------------------
function renderSaves() {
  const saves = state && state.saves;
  $("saves-last").textContent = SupportView.last(saves);
  $("saves-auto").disabled = !saves || isBusy();
  if (saves && document.activeElement !== $("saves-auto")) $("saves-auto").checked = saves.auto;
  $("saves-restore").disabled = !saves || isBusy();
}
$("saves-auto").addEventListener("change", async () => {
  const box = $("saves-auto"), res = await api("/api/settings", { auto_save_backups: box.checked });
  if (!res.ok) { box.checked = !box.checked; toast(res.data.error || "This could not be changed now.", true); }
  poll();
});

/** Choose a backup, confirm, and put it back. */
async function restoreBackup() {
  const res = await api("/api/saves");
  if (!res.ok) { toast(res.data.error || "The backups could not be read.", true); return; }
  const all = res.data.backups;
  if (!all.length) { noticeDialog("RESTORE A BACKUP", ["There is no backup of the saves you play with now."]); return; }
  const rows = all.map((b, i) => {
    const [when, what] = SupportView.backup(b);
    return h("label", { class: "choice", for: "backup-" + i },
      h("input", { type: "radio", name: "backup", id: "backup-" + i, value: b.id, checked: i === 0 }),
      h("span", { class: "choice-name" }, when), h("span", { class: "field-hint" }, what));
  });
  const list = h("div", { class: "backup-list", role: "radiogroup", "aria-label": "Backups" }, rows);
  const go = async () => {
    const at = rows.findIndex((row) => row.querySelector("input").checked);
    const chosen = all[Math.max(0, at)];
    modalClose();
    const ok = await confirmDialog([para(`Your saves go back to how they were on ${SupportView.date(chosen.when)}.`),
      para("The saves you have now are backed up first, so you can go back to them the same way.")], "PUT IT BACK");
    if (!ok) return;
    const done = await api("/api/saves/restore", { id: chosen.id });
    if (!done.ok) toast(done.data.error || "The backup could not be put back.", true);
    poll();
  };
  dialog("RESTORE A BACKUP", [para(`These are the backups of the saves you play with now, in the folder ${baseName(res.data.profile)}.`), list],
    [{ label: "CONTINUE", kind: "mint", submit: true }, { label: "CANCEL", onclick: (close) => close() }], go);
}
$("saves-restore").addEventListener("click", restoreBackup);

/** The last try stopped because the saves could not be backed up (`why`): what to send with the next one; null: nothing. */
function askNoBackup(why) {
  return new Promise((resolve) => {
    const end = (answer) => (close) => { close(); resolve(answer); };
    dialog("NO BACKUP OF YOUR SAVES", [para("Your saves could not be backed up: " + why),
      para("You can try again, or go on without a backup.")],
    [{ label: "TRY AGAIN", kind: "mint", onclick: end({}) },
      { label: "GO ON WITHOUT A BACKUP", onclick: end({ without_backup: true }) },
      { label: "CANCEL", onclick: end(null) }], null, () => resolve(null));
  });
}
if (state) renderSaves();
