import { Emitter } from "../events.js";
import { suggestionAt } from "./similarHelpers.js";

/**
 * Client side of "find more like this": starts a whole-video search for the selected track, follows its progress
 * (the work happens on the GPU server and continues if the page is closed), and holds the latest scenes.
 * Events: "change". `scan` is the server's results payload (scenes in seconds) or null.
 */
export class SimilarSearch extends Emitter {
  scan = null; threshold = null; busy = false; dead = false; error = null; selectedStart = null;
  #timer = null;
  constructor({ api, videoId, fps, pollMs = 1500 }) { super(); Object.assign(this, { api, videoId, fps, pollMs }); }

  /** The proposed objects, in video order (one box each). */
  get items() { return this.scan?.proposals ?? []; }
  get selected() { return this.items.find(s => s.start === this.selectedStart) ?? null; }
  /** Select a proposal (its suggested box is drawn on the video). */
  select(scene) { this.selectedStart = scene ? scene.start : null; this.emit("change"); }
  /** The box to draw on the video at time t for the selected scene, or null. */
  suggestion(t) {
    const sc = this.selected; if (!sc) return null;
    const m = suggestionAt(sc, t, this.scan.scan.interval_s ?? 2);
    return m && { ...m, label: this.scan.scan.label };
  }
  /** Move to the next scene you haven't decided on yet (wraps around). Returns it, or null when everything is decided. */
  advance() {
    const list = this.items; if (!list.length) return null;
    const i = Math.max(0, list.findIndex(s => s.start === this.selectedStart));
    for (let k = 1; k <= list.length; k++) { const s = list[(i + k) % list.length]; if (!s.verdict) { this.select(s); return s; } }
    this.select(null); return null;
  }
  get running() { return !!this.scan && ["preparing", "running"].includes(this.scan.scan.state); }

  /** Pick up the latest search of this video (so closing and reopening the page keeps your results). */
  async init() {
    try { const list = await this.api.similarList(this.videoId); if (list.length) await this.#load(list[0].id); } catch { /* feature unavailable */ }
  }

  async start(track, intervalSeconds, ref = {}) {
    this.error = null; this.busy = true; this.threshold = null; this.emit("change");
    try {
      const { id } = await this.api.similarStart(this.videoId, { track, interval_s: intervalSeconds, ...ref });
      await this.#load(id);
    } catch (e) { this.error = e.message; } finally { this.busy = false; this.emit("change"); }
  }

  async #load(id) {
    this.scan = await this.api.similarResults(id, this.threshold ?? undefined);
    this.emit("change");
    clearTimeout(this.#timer);
    if (this.running && !this.dead) this.#timer = setTimeout(() => this.#refresh(), this.pollMs);
  }
  async #refresh() {
    if (this.dead || !this.scan) return;
    try { await this.#load(this.scan.scan.id); } catch { this.#timer = setTimeout(() => this.#refresh(), 4000); }
  }

  /** Sensitivity slider: lower threshold = more scenes. Scenes are recomputed by the server from the stored hits (instant). */
  setPreset(name) { return this.setThreshold(this.scan.presets[name].threshold); }
  get preset() {
    const p = this.scan?.presets; if (!p) return null;
    return Object.entries(p).find(([, v]) => Math.abs(v.threshold - this.scan.threshold) < 1e-4)?.[0] ?? null;
  }
  async setThreshold(value) {
    if (!this.scan) return;
    this.threshold = value;
    const r = await this.api.similarResults(this.scan.scan.id, value);
    if (this.threshold === value) { this.scan = r; this.emit("change"); }
  }

  async mark(scene, verdict) { await this.verdict(scene, verdict, false); }
  /** Records the answer on screen at once (so the next proposal can follow immediately) and saves it in the background. */
  async verdict(scene, verdict, toggle = true) {
    const v = toggle && scene.verdict === verdict ? null : verdict, before = scene.verdict;
    scene.verdict = v; this.emit("change");
    try { await this.api.similarFeedback(this.scan.scan.id, scene.start, v); }
    catch (e) { scene.verdict = before; this.error = e.message; this.emit("change"); }
  }
  async cancel() { if (this.scan) { await this.api.similarDelete(this.scan.scan.id); this.scan = null; this.threshold = null; this.emit("change"); } }
  dispose() { this.dead = true; clearTimeout(this.#timer); }
}
