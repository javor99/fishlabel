import { fmtSpan } from "../ui/format.js";
import { Dialog } from "../ui/Dialog.js";
/** User-level actions. UI (buttons, keys) call these; they orchestrate store/player/selection. */
export class Commands {
  constructor({ store, player, selection, labels, viewport, assist, confirm = o => Dialog.confirm(o), notify = () => {} }) {
    Object.assign(this, { store, player, selection, labels, viewport, assist, confirm, notify });
  }
  get selected() { return this.selection.track == null ? null : this.store.find(this.selection.track, this.player.frame); }

  chooseLabel(name) {
    this.labels.setActive(name);
    const it = this.selected;
    if (it && it.label !== name) this.store.setLabel(it, name);
  }
  async deleteSelected(wholeTrack = false) {
    const it = this.selected; if (!it) return;
    if (wholeTrack) {
      const frames = this.store.index.keyframes(it.track).map(b => b.frame), secs = (Math.max(...frames) - Math.min(...frames) + 1) / this.player.fps;
      if (!await this.confirm({ title: `Delete the whole “${it.label}” track?`, danger: true, confirmLabel: "Delete track",
        message: `Track #${it.track} (${fmtSpan(secs)} on screen) will be removed from this video. You can bring it back with Ctrl+Z.` })) return;
      this.store.removeTrack(it.track);
    } else if (it.ghost) return;
    else this.store.remove(it);
    this.selection.clear();
  }
  copyToNextFrame() {
    const it = this.selected, p = this.player; if (!it || p.frame >= p.frameCount - 1) return;
    this.store.copyToFrame(it, p.frame + 1); p.seek(p.frame + 1);
  }
  copyFromPrevious() { if (this.player.frame > 0) this.store.copyFromPrevious(this.player.frame); }
  /** "Cut track here": remove the selected track after the current frame (Ctrl+Z brings it back). */
  cutTrackHere() {
    const it = this.selected; if (!it) return;
    const n = this.store.cutAfter(it);
    const secs = n / this.player.fps;
    this.notify(!n ? "Nothing after this frame to cut"
      : `Cut the track here — removed ${secs < 0.5 ? "the rest of it" : `${fmtSpan(secs)} after this frame`} (Ctrl+Z to undo)`);
  }
  cycleSelection(dir = 1) {
    const v = this.store.visibleAt(this.player.frame); if (!v.length) return;
    const i = v.findIndex(b => b.track === this.selection.track);
    this.selection.set(v[(i + (dir > 0 ? 1 : v.length - 1)) % v.length].track);
  }
  resetView() { this.viewport.reset(); }
}
