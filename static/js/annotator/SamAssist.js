import { Emitter } from "../events.js";
import { fmtSpan } from "../ui/format.js";

/**
 * Click-to-box + tracking via the backend's SAM endpoint.
 * Events: "state" -> { phase: "idle"|"waiting"|"tracking"|"error", count, total, message }.
 * The first streamed box appears immediately; the rest of the track fills in as frames arrive.
 */
const GENERIC = new Set(["fish", "fishes", "sea creature", "creature", "animal", "marine animal", "marine life", "object"]);

export class SamAssist extends Emitter {
  lastPrompt = ""; described = false;
  available = false; enabled = false; maxSeconds = 10; info = null;
  pending = null;            // {frame, x, y} while waiting for the first box (renderer draws a marker)
  #abort = null; dead = false; prep = null;
  constructor({ api, store, selection, labels, videoId, fps, getPrompt = () => "" }) {
    super(); Object.assign(this, { api, store, selection, labels, videoId, fps, getPrompt });
  }
  async init() {
    try { this.info = await this.api.assistStatus(); } catch { this.info = { available: false }; }
    this.available = !!this.info.available; this.enabled = this.available; this.maxSeconds = this.info.max_seconds ?? 10;
    this.emit("state", { phase: "idle" });
    if (this.available) this.#prewarm();
  }
  /** Make + upload a light copy of the video to the GPU in the background, so the first click is fast. */
  async #prewarm() {
    try {
      let st = await this.api.assistPrepare(this.videoId);
      this.prep = st; this.emit("prep", st);
      while (st.state === "preparing" && !this.dead) {
        await new Promise(r => setTimeout(r, 700));
        st = await this.api.assistPrepareStatus(this.videoId); this.prep = st; this.emit("prep", st);
      }
    } catch (e) { this.emit("prep", { state: "error", detail: e.message, pct: 0 }); }
  }
  toggle() { if (this.available) { this.enabled = !this.enabled; this.emit("state", { phase: "idle" }); } }
  get busy() { return this.#abort !== null; }

  async requestAt(frame, p, opts = {}) {
    if (!this.enabled || this.busy || !this.labels.active || this.store.readOnly) return false;
    this.#abort = new AbortController(); this.pending = { frame, x: p.x, y: p.y };
    this.emit("state", { phase: "waiting" });
    const total = Math.round(this.maxSeconds * this.fps) + 1;
    let track = null, count = 0, opened = false, label = null, trackLabel = null, cutNote = "";
    try {
      for await (const d of this.api.assistTrack(this.videoId, { frame, x: p.x, y: p.y, prompt: opts.prompt ?? (this.getPrompt() || null) }, this.#abort.signal)) {
        if (d.error) throw new Error(d.error);
        if (d.ping) continue;
        if (d.stage) { this.emit("state", { phase: "waiting", stage: d.stage, pct: d.pct, detail: d.detail, prompt: this.lastPrompt, described: this.described }); continue; }
        if (d.cut_after !== undefined) {                                   // the AI saw the track slide onto another creature
          if (track !== null) { this.store.trimTrack(track, d.cut_after); count = this.store.boxes.filter(b => b.track === track).length; }
          cutNote = ` — stopped where it ${d.reason || "left the creature"}`;
          continue;
        }
        if (d.restart) {                                                    // a longer track was found with another name: replace the short one
          if (track !== null) this.store.discardTrack(track);
          count = 0;
          if (d.prompt && !GENERIC.has(d.prompt.trim().toLowerCase())) { this.lastPrompt = d.prompt; trackLabel = await this.#labelFor([d.prompt]); }
          continue;
        }
        if (d.frame === undefined) {
          this.lastPrompt = d.prompt; this.described = !!d.described;
          label = opts.label ? Promise.resolve(opts.label) : this.#labelFor(d.prompts?.length ? d.prompts : (d.prompt ? [d.prompt] : []));   // resolved while SAM works
          this.emit("state", { phase: "waiting", prompt: d.prompt, described: this.described }); continue;
        }
        if (!opened) { track = this.store.beginAuto(); opened = true; this.pending = null; this.selection.set(track); }
        this.store.appendAuto(track, trackLabel ??= (await label) ?? this.labels.active, [d]);
        this.emit("state", { phase: "tracking", count: ++count, total, seconds: count / this.fps, totalSeconds: total / this.fps, prompt: this.lastPrompt, described: this.described });
      }
      this.emit("state", { phase: "idle", message: `${fmtSpan(count / this.fps)} tracked${this.lastPrompt ? ` (“${this.lastPrompt}”)` : ""}${cutNote}` });
    } catch (e) {
      if (e.name === "AbortError") this.emit("state", { phase: "idle", message: count ? `Stopped after ${fmtSpan(count / this.fps)}` : "" });
      else this.emit("state", { phase: "error", message: e instanceof TypeError ? "Lost the connection to FishLabel (is the server still running?). Try clicking again." : e.message });
    } finally { this.pending = null; this.#abort = null; }
    return true;
  }
  /** The track is labelled with what the AI (or you) named it: an existing species if one matches, otherwise a new one. */
  async #labelFor(names) {
    if (!names.length) return this.labels.active;
    // A generic name ("fish") must not swallow a specific one ("wrasse"): match specific names first, and if the AI gave
    // one that is not in the list yet, make a new species for it instead of falling back to "Fish (unidentified)".
    const specific = names.filter(n => !GENERIC.has(n.trim().toLowerCase()));
    const existing = this.labels.match(specific.length ? specific : names);
    if (existing) return existing;
    const mk = this.labels.suggest(specific.length ? specific : names);
    try {
      const saved = await this.api.saveLabels([...this.labels.labels.map(({ name, color }) => ({ name, color })), mk]);
      this.labels.replace(saved);
      return this.labels.match([mk.name]) ?? mk.name;
    } catch { return this.labels.active; }
  }
  cancel() { this.#abort?.abort(); }
  dispose() { this.dead = true; }
}
