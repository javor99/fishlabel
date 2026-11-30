import { $, esc } from "../util.js";
import { Toasts } from "../ui/Toasts.js";
import { fmtSpan } from "../ui/format.js";
import { planLabelChanges, describeRemoval } from "./labelPlan.js";

/** Sidebar panels: each renders from model state and forwards user intent to Commands. */
export class LabelPanel {
  constructor(el, { store, labels, selection, player, commands, onEdit }) {
    Object.assign(this, { el, store, labels, selection, player, commands });
    el.onclick = e => { const d = e.target.closest(".lab"); if (d) commands.chooseLabel(d.dataset.n); };
    $("#b-labels").onclick = onEdit;
  }
  render() {
    const secs = this.store.screenTimeByLabel(this.player.fps), sel = this.commands.selected, cur = sel ? sel.label : this.labels.active;
    this.el.innerHTML = this.labels.labels.map((l, i) => `<div class="lab ${l.name === cur ? "on" : ""}" data-n="${esc(l.name)}" style="--lc:${l.color}">
      <span class="sw" style="background:${l.color}"></span>${esc(l.name)}<span class="n" title="time on screen">${secs[l.name] ? fmtSpan(secs[l.name]) : ""}</span>${i < 9 ? `<span class="k">${i + 1}</span>` : ""}</div>`).join("");
  }
}

export class SelectionPanel {
  constructor(el, { store, labels, commands }) { Object.assign(this, { el, store, labels, commands }); }
  render() {
    const it = this.commands.selected, c = this.commands;
    if (!it) { this.el.innerHTML = `<h3>Selected</h3><div class="dim" style="font-size:12px">Click a box to select it, or drag on the video to draw a new one with the highlighted label.</div>`; return; }
    const known = this.labels.has(it.label);
    this.el.innerHTML = `<h3>Selected · track #${it.track}${it.ghost ? " (interpolated)" : ""}</h3>
      <div class="field"><label>Label</label><select id="sl">${this.labels.labels.map(l => `<option ${l.name === it.label ? "selected" : ""}>${esc(l.name)}</option>`).join("")}${known ? "" : `<option selected>${esc(it.label)}</option>`}</select></div>
      <div class="field"><label>Note (behaviour, confidence…)</label><input id="sn" value="${esc(it.note || "")}" ${it.ghost ? "disabled" : ""}></div>
      <div class="btnrow"><button id="sd" title="D">Copy → next frame</button>
      <button id="se" title="E" ${it.ghost ? "disabled" : ""}>${it.end ? "✔ Track ends here" : "Track ends here"}</button>
      <button class="danger" id="sx" title="Del">Delete</button></div>`;
    $("#sl", this.el).onchange = e => c.chooseLabel(e.target.value);
    $("#sn", this.el).oninput = e => { it.note = e.target.value || undefined; if (!it.note) delete it.note; this.store.touch(true); };
    $("#sd", this.el).onclick = () => c.copyToNextFrame();
    $("#se", this.el).onclick = () => c.toggleEndOfTrack();
    $("#sx", this.el).onclick = () => c.deleteSelected(false);
  }
}

export class BoxListPanel {
  constructor(el, { store, labels, selection, player }) {
    Object.assign(this, { el, store, labels, selection, player });
    el.onclick = e => { const d = e.target.closest(".it"); if (d) selection.set(+d.dataset.t); };
  }
  render() {
    const v = this.store.visibleAt(this.player.frame);
    this.el.innerHTML = v.map(b => `<div class="it ${b.track === this.selection.track ? "on" : ""}" data-t="${b.track}"><span class="sw" style="background:${this.labels.colorOf(b.label)}"></span>${esc(b.label)}<i>#${b.track}${b.ghost ? " · interp" : ""}</i></div>`).join("") || `<div class="dim" style="font-size:12px">None</div>`;
  }
}

/** Modal to add / recolour / reorder / rename / delete species. Deleting a species deletes its boxes everywhere. */
export class LabelEditor {
  constructor(modal, { api, labels, store, player }) { Object.assign(this, { m: modal, api, labels, store, player }); }
  async open() {
    const m = this.m; let items = this.labels.labels.map(l => ({ ...l, orig: l.name }));
    let usage = {}; try { usage = await this.api.labelUsage(); } catch { /* offline: counts just won't show */ }
    const local = this.store.screenTimeByLabel(this.player.fps), secs = n => usage[n]?.seconds ?? local[n] ?? 0;
    const draw = () => {
      m.innerHTML = `<div class="box"><h3>Species</h3>
        ${items.map((l, i) => `<div class="lrow"><input type="color" value="${l.color}" data-i="${i}" data-k="color"><input type="text" value="${esc(l.name)}" data-i="${i}" data-k="name">
          <span class="dim" style="font-size:12px;min-width:62px;text-align:right">${l.orig && secs(l.orig) ? fmtSpan(secs(l.orig)) : ""}</span>
          <button data-up="${i}" title="Move up">↑</button><button class="danger" data-rm="${i}" title="Delete this species${l.orig && secs(l.orig) ? ` and its ${fmtSpan(secs(l.orig))} of labelled footage` : ""}">✕</button></div>`).join("")}
        <div class="lrow"><button id="ladd">+ Add species</button></div>
        <div class="dim" style="font-size:12px;margin:6px 0;max-width:420px">Renaming updates the species in all your videos. <b>Deleting a species also deletes everything labelled with it</b> (you'll be asked first).</div>
        <div class="btnrow"><button class="primary" id="lok">Save</button><button id="lcancel">Cancel</button></div></div>`;
      m.querySelectorAll("input").forEach(i => i.oninput = () => items[+i.dataset.i][i.dataset.k] = i.value);
      m.querySelectorAll("[data-rm]").forEach(b => b.onclick = () => { items.splice(+b.dataset.rm, 1); draw(); });
      m.querySelectorAll("[data-up]").forEach(b => b.onclick = () => { const i = +b.dataset.up; if (i > 0) { [items[i - 1], items[i]] = [items[i], items[i - 1]]; draw(); } });
      $("#ladd", m).onclick = () => { items.push({ name: "New species", color: "#" + Math.floor(Math.random() * 0xffffff).toString(16).padStart(6, "0") }); draw(); };
      $("#lcancel", m).onclick = () => m.classList.add("hidden");
      $("#lok", m).onclick = () => this.#save(items, usage, local);
    };
    draw(); m.classList.remove("hidden");
  }
  async #save(items, usage, local) {
    items = items.filter(l => l.name.trim());
    const { removed, renamed } = planLabelChanges(this.labels.labels, items);
    const warning = describeRemoval(removed, usage, local);
    if (warning && !confirm(warning)) return;                                  // user changed their mind: nothing happens
    try {
      for (const r of renamed) await this.api.renameLabel(r.from, r.to);       // every video
      let goneSeconds = 0;
      for (const name of removed) { goneSeconds += (await this.api.deleteLabel(name)).removed_seconds ?? 0; }   // list + footage in every video
      if (renamed.length) this.store.renameLabels(Object.fromEntries(renamed.map(r => [r.from, r.to])));
      if (removed.length) this.store.removeByLabels(removed);                  // the open video updates immediately
      const saved = await this.api.saveLabels(items.map(({ name, color }) => ({ name, color })));   // order, colours, new species
      this.labels.replace(saved, Object.fromEntries(renamed.map(r => [r.from, r.to])));
      this.m.classList.add("hidden");
      if (removed.length) Toasts.show(`Removed ${removed.length === 1 ? `“${removed[0]}”` : `${removed.length} species`}${goneSeconds ? ` and ${fmtSpan(goneSeconds)} of labelled footage` : ""}`, { kind: "ok" });
    } catch (e) { Toasts.show(`Couldn't save species: ${e.message.slice(0, 100)}`, { kind: "err" }); }
  }
}
