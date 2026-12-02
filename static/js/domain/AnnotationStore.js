import { Emitter } from "../events.js";
import { TrackIndex } from "./TrackIndex.js";
import { Interpolator } from "./Interpolator.js";
import { UndoHistory } from "./UndoHistory.js";

/**
 * Aggregate root for all boxes of one video. Owns mutation rules (tracks, keyframes,
 * interpolation, undo); knows nothing about the DOM, canvas or HTTP.
 * Events: "change" ({live}) after any mutation; live=true means mid-drag (cheap path).
 */
export class AnnotationStore extends Emitter {
  version = 0;
  readOnly = false;            // someone else holds the edit lock: every mutation is refused here, in one place
  constructor(boxes, { fps, frameCount }) {
    super();
    this.boxes = boxes; this.frameCount = frameCount;
    this.interpolator = new Interpolator(Math.round(6 * fps));
    this.history = new UndoHistory();
    this.nextId = Math.max(0, ...boxes.map(b => b.id || 0)) + 1;
    this.nextTrack = Math.max(0, ...boxes.map(b => b.track || 0)) + 1;
    boxes.forEach(b => { b.id ??= this.nextId++; b.track ??= this.nextTrack++; });
    this.#reindex();
  }

  /* ---- queries ---- */
  /** Real keyframe boxes plus interpolated "ghost" boxes visible on `frame`. */
  visibleAt(frame) {
    if (this.#cache?.frame === frame) return this.#cache.list;
    const real = this.index.boxesAt(frame), have = new Set(real.map(b => b.track)), list = [...real];
    for (const [track, kfs] of this.index.tracks) {
      if (have.has(track)) continue;
      const g = this.interpolator.at(kfs, frame); if (g) list.push(g);
    }
    this.#cache = { frame, list }; return list;
  }
  find(track, frame) { return this.visibleAt(frame).find(b => b.track === track) ?? null; }
  /** Time on screen (seconds): distinct moments with at least one box, optionally of one species. */
  screenTime(fps, label = null) { return this.#frames(label, false).size / fps; }
  autoScreenTime(fps) { return this.#frames(null, true).size / fps; }
  screenTimeByLabel(fps) { const m = new Map(); for (const b of this.boxes) (m.get(b.label) ?? m.set(b.label, new Set()).get(b.label)).add(b.frame); return Object.fromEntries([...m].map(([k, v]) => [k, v.size / fps])); }
  #frames(label, autoOnly) { const s = new Set(); for (const b of this.boxes) if ((label == null || b.label === label) && (!autoOnly || b.auto)) s.add(b.frame); return s; }
  countByLabel() { const c = {}; for (const b of this.boxes) c[b.label] = (c[b.label] || 0) + 1; return c; }
  serialize() { return this.boxes.map(b => ({ ...b, x: +b.x.toFixed(2), y: +b.y.toFixed(2), w: +b.w.toFixed(2), h: +b.h.toFixed(2) })); }

  /* ---- undoable commands ---- */
  /** Run `fn` as one undoable step. */
  transaction(fn) { if (this.readOnly) return undefined; this.history.record(this.boxes); const r = fn(); this.#commit(); return r; }
  undo() { if (this.readOnly) return; const s = this.history.undo(this.boxes); if (s) { this.boxes = s; this.#commit(); } }
  redo() { if (this.readOnly) return; const s = this.history.redo(this.boxes); if (s) { this.boxes = s; this.#commit(); } }

  create(frame, rect, label, track = this.nextTrack++) {
    return this.transaction(() => this.#insert(frame, rect, label, track));
  }
  /** One new track from several sightings ({frame, x, y, w, h}): ONE undo step. The boxes in between are interpolated and the
   *  track ends at the last sighting. Returns the new track number, or null. */
  createTrack(sightings, label) {
    if (this.readOnly || !sightings.length) return null;
    const track = this.nextTrack++, sorted = [...sightings].sort((a, b) => a.frame - b.frame);
    this.transaction(() => { for (const d of sorted) this.#insert(d.frame, d, label, track); this.boxes.at(-1).end = true; });
    return track;
  }
  remove(box) { if (!box || box.ghost) return; this.transaction(() => { this.boxes = this.boxes.filter(b => b !== box); }); }
  removeTrack(track) { this.transaction(() => { this.boxes = this.boxes.filter(b => b.track !== track); }); }
  /** The label belongs to the animal (track), not one frame: relabel every box of the track. */
  /** Species deleted: its boxes vanish. Not undoable (the species itself is gone), so history is cleared. */
  removeByLabels(names) {
    const gone = new Set(names), before = this.boxes.length;
    this.boxes = this.boxes.filter(b => !gone.has(b.label));
    this.history.clear(); this.#commit();
    return before - this.boxes.length;
  }
  setLabel(box, label) { this.transaction(() => { for (const b of this.boxes) if (b.track === box.track) b.label = label; }); }
  /** Cut the track here: delete this track's boxes AFTER `box`'s frame. An interpolated (ghost) box is first made real so
   *  the track still reaches this frame. Returns how many boxes were removed (0 = nothing came after). One undo step. */
  cutAfter(box) {
    if (!box || !this.boxes.some(b => b.track === box.track && b.frame > box.frame)) return 0;
    return this.transaction(() => {
      const at = this.materialize(box), before = this.boxes.length;
      this.boxes = this.boxes.filter(b => !(b.track === at.track && b.frame > at.frame));
      return before - this.boxes.length;
    }) ?? 0;
  }
  renameLabels(map) { this.transaction(() => this.boxes.forEach(b => { if (map[b.label]) b.label = map[b.label]; })); }
  copyToFrame(box, frame) { return this.transaction(() => this.#insert(frame, box, box.label, box.track)); }
  copyFromPrevious(frame) {
    const here = new Set(this.index.boxesAt(frame).map(b => b.track));
    const src = this.index.boxesAt(frame - 1).filter(b => !here.has(b.track) && !b.end);
    if (!src.length) return 0;
    this.transaction(() => src.forEach(b => this.#insert(frame, b, b.label, b.track)));
    return src.length;
  }
  /** Convert all interpolated boxes to real ones. Returns how many would be created. */
  bakePreview() { return [...this.#ghosts()]; }
  bake(ghosts) { this.transaction(() => ghosts.forEach(g => this.boxes.push({ id: this.nextId++, frame: g.frame, track: g.track, label: g.label, x: g.x, y: g.y, w: g.w, h: g.h }))); }

  /** Assisted tracking adds many boxes as ONE undo step: beginAuto() once, then appendAuto() per batch. */
  beginAuto() { if (this.readOnly) return null; this.history.record(this.boxes); return this.nextTrack++; }
  /** Drops every box of an assisted track that is still being built (no undo step: it is part of the same click). */
  discardTrack(track) { this.boxes = this.boxes.filter(b => b.track !== track); this.#commit(); }
  appendAuto(track, label, items) {
    for (const d of items) {
      const b = { id: this.nextId++, frame: d.frame, track, label, x: d.x, y: d.y, w: d.w, h: d.h, auto: true };
      if (d.end) b.end = true;
      this.boxes.push(b);
    }
    this.#commit();
  }

  /* ---- live editing (used by drag tools; call beginEdit once, then mutate + touch) ---- */
  beginEdit() { if (this.readOnly) return; this.history.record(this.boxes); }
  /** Promote a ghost to a real keyframe (no separate undo step). */
  materialize(box) {
    if (!box.ghost) return box;
    const b = { id: this.nextId++, frame: box.frame, track: box.track, label: box.label, x: box.x, y: box.y, w: box.w, h: box.h };
    this.boxes.push(b); this.#reindex(); return b;
  }
  touch(live = false) { this.#cache = null; this.version++; this.emit("change", { live }); if (!live) this.#reindex(); }
  endEdit() { this.#commit(); }

  /* ---- internals ---- */
  #cache = null;
  #reindex() { this.index = new TrackIndex(this.boxes); this.#cache = null; }
  #commit() { this.#reindex(); this.version++; this.emit("change", { live: false }); }
  #insert(frame, r, label, track) {
    this.boxes = this.boxes.filter(b => !(b.track === track && b.frame === frame));
    const b = { id: this.nextId++, frame, track, label, x: r.x, y: r.y, w: r.w, h: r.h };
    this.boxes.push(b); return b;
  }
  *#ghosts() {
    for (const kfs of this.index.tracks.values())
      for (const [a, b] of this.interpolator.spans(kfs))
        for (let f = a.frame + 1; f < b.frame; f++) yield this.interpolator.at(kfs, f);
  }
}
