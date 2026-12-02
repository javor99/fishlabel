import { $, esc } from "../util.js";
import { Toasts } from "../ui/Toasts.js";
import { fmtClock, fmtSpan } from "../ui/format.js";
import { storage } from "../util.js";
import { matchStrength } from "./similarHelpers.js";
import { planLabelChanges, removalDetails } from "./labelPlan.js";
import { Dialog } from "../ui/Dialog.js";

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
  constructor(el, { store, labels, commands, similar, canSearch = () => false, duration = 0, player }) { Object.assign(this, { el, store, labels, commands, similar, canSearch, duration, player }); }
  render() {
    const it = this.commands.selected, c = this.commands;
    if (!it) { this.el.innerHTML = `<h3>Selected</h3><div class="dim" style="font-size:12px">Click a box to select it, or drag on the video to draw a new one with the highlighted label.</div>
      ${this.similar ? `<div class="hint" style="margin-top:8px">🔎 <b>Find similar</b> appears here once a box is selected: it scans the whole video for scenes that look like that animal.</div>` : ""}`; return; }
    this.el.innerHTML = `<h3>Selected · ${esc(it.label)} · #${it.track}${it.ghost ? " (interpolated)" : ""}</h3>
      <div class="field"><label>Note (behaviour, confidence…)</label><input id="sn" value="${esc(it.note || "")}" ${it.ghost ? "disabled" : ""}></div>
      <div class="btnrow"><button id="sd" title="D">Copy → next frame</button>
      <button id="se" title="E: remove this track after this frame (Ctrl+Z undoes it)">Cut track here</button>
      <button class="danger" id="sx" title="Del">Delete</button></div>${this.#finder(it)}`;
    $("#sn", this.el).oninput = e => { it.note = e.target.value || undefined; if (!it.note) delete it.note; this.store.touch(true); };
    $("#sd", this.el).onclick = () => c.copyToNextFrame();
    $("#se", this.el).onclick = () => c.cutTrackHere();
    $("#sx", this.el).onclick = () => c.deleteSelected(false);
    const find = $("#sfind", this.el), sel = $("#sint", this.el);
    if (find) {
      const est = () => { const s = +sel.value; $("#sest", this.el).textContent = `Scans all ${fmtSpan(this.duration)}: about ${fmtSpan(this.duration / s / 7 + 27)} on the GPU`; storage.set("fl_sim_int", s); };
      sel.onchange = est; est();
      find.onclick = () => this.similar.start(it.track, +sel.value);
    }
  }
  #finder(it) {
    if (!this.similar || it.ghost) return "";
    const ok = this.canSearch(), saved = storage.get("fl_sim_int", 2);
    return `<div class="simfind"><button id="sfind" ${ok ? "" : "disabled"} title="${ok ? "Scan the whole video for scenes that look like this track" : "Needs the SAM worker"}">🔎 Find similar</button>
      <select id="sint" title="How often to look">${[[1, "every 1 s"], [2, "every 2 s"], [5, "every 5 s"], [10, "every 10 s"]].map(([v, t]) => `<option value="${v}" ${v === saved ? "selected" : ""}>${t}</option>`).join("")}</select></div>
      <div class="hint" id="sest" style="margin-top:6px"></div>`;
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

/** "Find similar" results, written to be followed step by step:
 *  1. pick a possible match -> the video jumps there and a gold dashed box is drawn on the animal,
 *  2. decide: Add box / Add & track / Not it -> it moves on to the next suggestion. */
export class SimilarPanel {
  #shell = null;
  constructor(el, { similar, onSelect, onAdd, onTrack, onReject }) {
    Object.assign(this, { el, similar, onSelect, onAdd, onTrack, onReject });
    similar.on("change", () => this.render());
    el.onclick = e => {
      const btn = e.target.closest("button[data-a]"), card = e.target.closest(".scene");
      const scene = card && this.similar.scan?.scenes.find(s => String(s.start) === card.dataset.start);
      if (btn) {
        const a = btn.dataset.a, sel = this.similar.selected;
        if (a === "clear" || a === "stop") this.similar.cancel();
        else if (a === "strict" || a === "balanced" || a === "loose") this.similar.setPreset(a);
        else if (a === "next") { const n = this.similar.advance(); if (n) this.onSelect(n); }
        else if (sel && a === "add") this.onAdd(sel);
        else if (sel && a === "track") this.onTrack(sel);
        else if (sel && a === "reject") this.onReject(sel);
        return;
      }
      if (scene) { this.similar.select(scene); this.onSelect(scene); }
    };
  }
  render() {
    const sm = this.similar, d = sm.scan;
    if (!d && !sm.busy && !sm.error) { this.el.classList.add("hidden"); this.#shell = null; return; }
    this.el.classList.remove("hidden");
    const key = d ? `${d.scan.id}|${d.scan.state}` : sm.error ? "error" : "starting";
    if (key !== this.#shell) { this.#shell = key; this.#renderShell(d); }
    this.#renderLive(d);
  }
  #renderShell(d) {
    const sm = this.similar;
    if (!d) { this.el.innerHTML = `<h3>🔎 Find similar</h3>${sm.error ? `<div class="hint" style="color:var(--danger)">${esc(sm.error)}</div>` : `<div class="hint"><span class="spin"></span>Starting…</div>`}`; return; }
    const sc = d.scan, head = `<h3>🔎 More like “${esc(sc.label)}” <button data-a="clear" class="ghost" title="Remove these results">Clear</button></h3>`;
    if (["preparing", "running"].includes(sc.state))
      this.el.innerHTML = `${head}<div class="simbar"><i></i></div><div class="hint" id="sim-live"></div><div class="btnrow" style="margin-top:8px"><button data-a="stop">Stop</button></div>`;
    else if (sc.state === "error") this.el.innerHTML = `${head}<div class="hint" style="color:var(--danger)">${esc(sc.error || "The search failed")}</div>`;
    else this.el.innerHTML = `${head}<div class="hint" id="sim-sum"></div><div id="sim-strict"></div><div id="sim-list" class="simlist"></div>`;
  }
  #renderLive(d) {
    if (!d) return;
    const sc = d.scan, el = this.el;
    if (["preparing", "running"].includes(sc.state)) {
      const p = sc.progress, bar = $(".simbar i", el), live = $("#sim-live", el); if (!bar) return;
      bar.style.width = `${Math.max(3, p.pct || 0)}%`;
      live.textContent = sc.state === "preparing" ? `Preparing the video… ${sc.stage}`
        : !p.total_s ? "Starting the scan…" : `Looking through the video: ${fmtSpan(p.done_s)} of ${fmtSpan(p.total_s)} done${p.eta_s ? ` · about ${fmtSpan(p.eta_s)} left` : ""}`;
      return;
    }
    if (sc.state !== "done") return;
    const list = $("#sim-list", el); if (!list) return;
    const n = d.scenes.length, left = d.scenes.filter(s => !s.verdict).length;
    $("#sim-sum", el).innerHTML = n
      ? `Found <b>${n} possible match${n === 1 ? "" : "es"}</b> (${fmtSpan(d.screen_time_s)} on screen). <b>Click one</b> to jump to it: the suggested box is drawn on the video in <span class="gold">gold</span>. ${left ? `${left} still to decide.` : "All decided."}`
      : d.reference_screen_time_s > 0 ? `Nothing else like this: the only match is the track you started from (${fmtSpan(d.reference_screen_time_s)}).` : "No other matches found.";
    const pr = d.presets, cur = this.similar.preset;
    $("#sim-strict", el).innerHTML = pr ? `<div class="strict"><span>How strict?</span><div class="seg">${["strict", "balanced", "loose"].map(k =>
      `<button data-a="${k}" class="${cur === k ? "on" : ""}" title="${{ strict: "Only close lookalikes", balanced: "Recommended", loose: "Also weaker guesses (more wrong ones)" }[k]}">${{ strict: "Strict", balanced: "Balanced", loose: "Loose" }[k]} <i>${pr[k].scenes}</i></button>`).join("")}</div></div>
      <div class="hint tiny">Strict shows only close lookalikes. Loose adds weaker guesses (more wrong ones).${d.auto_threshold || d.thresholds?.low_confidence ? " This animal doesn't stand out much from the background, so check every result." : ""}</div>` : "";
    const sel = this.similar.selected;
    list.innerHTML = d.scenes.map((s, i) => {
      const st = matchStrength(s.score, pr), on = sel && sel.start === s.start;
      const verdict = s.verdict === "accept" ? `<span class="vd ok">✓ Added</span>` : s.verdict === "reject" ? `<span class="vd no">✕ Not it</span>` : "";
      return `<div class="scene ${on ? "sel" : ""} ${s.verdict === "reject" ? "rej" : ""}" data-start="${s.start}" title="Click to jump here and see the suggested box">
        ${s.best.thumb ? `<img alt="" src="data:image/jpeg;base64,${s.best.thumb}">` : `<div class="noimg"></div>`}
        <div class="sc-main"><b>Possible match ${i + 1}</b><span>${fmtClock(s.start)} – ${fmtClock(s.end)} · ${fmtSpan(s.duration)}</span><span class="tone ${st.tone}">${st.text}</span></div>${verdict}</div>
        ${on && s.verdict ? `<div class="scact"><div class="hint">${s.verdict === "accept" ? "✓ Added — this whole stretch is labelled (Ctrl+Z undoes it)." : "✕ Marked “not it”."}</div>
          ${s.verdict === "accept" ? "" : `<button data-a="add" class="ghost">Add it after all</button>`}<button data-a="next" class="ghost">Next →</button></div>` : ""}
        ${on && !s.verdict ? `<div class="scact"><div class="hint">The gold box on the video is the suggested “${esc(sc.label)}”. Is it right?</div>
          <button data-a="add" class="primary" title="Label this whole stretch of video">✓ Add this match</button>
          <button data-a="track" title="Add it and let SAM follow it for up to 10 s">✦ Add &amp; track</button>
          <button data-a="reject" title="Not the same animal">✕ Not it</button>
          <button data-a="next" class="ghost">Skip →</button></div>` : ""}`;
    }).join("");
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
    const lost = removalDetails(removed, usage, local);
    if (lost && !await Dialog.confirm({                                        // user changed their mind: nothing happens
      title: removed.length === 1 ? `Delete “${removed[0]}”?` : `Delete ${removed.length} species?`,
      message: `This also removes ${fmtSpan(lost.total)} of labelled footage from your videos. This can't be undone.`,
      items: lost.items.map(i => ({ name: i.name, color: this.labels.colorOf(i.name), detail: `${fmtSpan(i.seconds)} on screen${i.videos > 1 ? ` · ${i.videos} videos` : ""}` })),
      confirmLabel: removed.length === 1 ? "Delete species" : "Delete species", danger: true })) return;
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
