/** Debounced persistence of the store; reports status through a callback. */
export class AutoSaver {
  #timer = null; #saved = 0;
  constructor({ api, videoId, store, onStatus, onLost = () => {}, delay = 700 }) {
    Object.assign(this, { api, videoId, store, onStatus, onLost, delay });
    this.#saved = store.version;
    this.unsub = store.on("change", () => this.#schedule());
    this.beforeUnload = e => { if (this.dirty) { e.preventDefault(); e.returnValue = ""; } };
    window.addEventListener("beforeunload", this.beforeUnload);
  }
  get dirty() { return this.store.version !== this.#saved; }
  dispose() { clearTimeout(this.#timer); this.unsub(); window.removeEventListener("beforeunload", this.beforeUnload); this.disposed = true; }
  #schedule() { this.onStatus("Unsaved…"); clearTimeout(this.#timer); this.#timer = setTimeout(() => this.flush(), this.delay); }
  async flush() {
    clearTimeout(this.#timer);
    if (!this.dirty) return;
    const version = this.store.version;
    this.onStatus("Saving…");
    try {
      await this.api.saveAnnotations(this.videoId, this.store.serialize());
      this.#saved = Math.max(this.#saved, version);
      if (!this.disposed) { this.dirty ? this.#schedule() : this.onStatus("Saved ✓"); }
    } catch (e) {
      if (e.status === 423) { this.onLost(e); return; }          // someone else is editing now: stop retrying, tell the user
      if (!this.disposed) { this.onStatus("Save failed – retrying", true); this.#timer = setTimeout(() => this.flush(), 3000); } }
  }
}
