import { Emitter } from "../events.js";

/**
 * Keeps this tab's right to edit one video. Only one editor per video at a time; everyone else gets a read-only view.
 * Events: "change" ({editing, holder}). While read-only it politely re-checks and reports when the video is free.
 */
export class EditLock extends Emitter {
  editing = false; holder = null; #beat = null; #watch = null; dead = false;
  constructor(api, videoId) {
    super(); this.api = api; this.videoId = videoId;
    // one id per browser tab (survives reload so a reload keeps its own lock instead of fighting itself)
    try { this.tab = sessionStorage.getItem("fl-tab") || crypto.randomUUID(); sessionStorage.setItem("fl-tab", this.tab); } catch { this.tab = crypto.randomUUID(); }
    this.onHide = () => { if (this.editing) this.api.lockRelease(this.videoId); };
    window.addEventListener("pagehide", this.onHide);
  }
  async acquire() {
    try {
      const { heartbeat_s } = await this.api.lockAcquire(this.videoId, this.tab);
      this.#set(true, null); this.#startBeat((heartbeat_s || 15) * 1000);
    } catch (e) {
      if (e.status !== 423) throw e;
      this.#set(false, e.holder ?? "someone"); this.#startWatch();
    }
    return this.editing;
  }
  #set(editing, holder) {
    const changed = editing !== this.editing || holder !== this.holder;
    this.editing = editing; this.holder = holder; if (changed) this.emit("change", { editing, holder });
  }
  #startBeat(ms) {
    clearInterval(this.#beat);
    this.#beat = setInterval(async () => {
      try { await this.api.lockBeat(this.videoId); }
      catch (e) { if (e.status === 423) this.lost(e.holder); }          // network blips are ignored; a 423 means we were replaced
    }, ms);
  }
  /** Someone took over (or an admin did). Become read-only and wait for it to be free. */
  lost(holder) {
    clearInterval(this.#beat); this.#set(false, holder ?? "someone else"); this.#startWatch();
  }
  #startWatch() {
    clearInterval(this.#watch);
    this.#watch = setInterval(async () => {
      if (this.dead || this.editing) return;
      try { await this.api.lockAcquire(this.videoId, this.tab); this.emit("free"); clearInterval(this.#watch); this.#set(true, null); }
      catch (e) { if (e.status === 423) this.#set(false, e.holder ?? this.holder); }
    }, 8000);
  }
  dispose() {
    this.dead = true; clearInterval(this.#beat); clearInterval(this.#watch);
    window.removeEventListener("pagehide", this.onHide);
    if (this.editing) this.api.lockRelease(this.videoId);
  }
}
