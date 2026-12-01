import { fmtTime, storage } from "../util.js";
import { fmtSpan } from "../ui/format.js";

export const LANE_H = 22, GUTTER = 124, COLLAPSED_H = 46;
export const SNAP_PX = 10;            // a click within this many pixels of a labelled frame jumps to that exact frame

/** Pure: the frame in `sorted` (ascending) closest to `target`, or null if none is within `tolerance` frames. */
export function nearestFrame(sorted, target, tolerance) {
  if (!sorted.length) return null;
  let lo = 0, hi = sorted.length - 1;
  while (lo < hi) { const mid = (lo + hi) >> 1; if (sorted[mid] < target) lo = mid + 1; else hi = mid; }
  let best = sorted[lo];
  if (lo > 0 && Math.abs(sorted[lo - 1] - target) <= Math.abs(best - target)) best = sorted[lo - 1];
  return Math.abs(best - target) <= tolerance ? best : null;
}

/** Pure: one lane per species that has boxes, in species-list order. Easy to test without a canvas. */
export function buildLanes(store, labelOrder, colorOf, fps = 25) {
  const by = new Map();
  for (const b of store.boxes) {
    let l = by.get(b.label); if (!l) by.set(b.label, l = { name: b.label, frames: new Set(), spans: [], tracks: new Set(), count: 0 });
    l.frames.add(b.frame); l.tracks.add(b.track); l.count++;
  }
  for (const kfs of store.index.tracks.values())
    for (const [a, b] of store.interpolator.spans(kfs)) if (b.frame - a.frame > 1) by.get(a.label)?.spans.push([a.frame, b.frame]);
  const order = [...labelOrder.filter(n => by.has(n)), ...[...by.keys()].filter(n => !labelOrder.includes(n))];
  return order.map(n => ({ ...by.get(n), color: colorOf(n), seconds: by.get(n).frames.size / fps }));
}

/** Scrubbable strip. Collapsed: one combined heat strip. Expanded: one lane per species (colour-coded) so overlapping
 *  species can be told apart. */
export class Timeline {
  dirty = true; #img = null; #w = 0; #h = COLLAPSED_H; #lanes = []; overlay = null;
  constructor(canvas, { store, player, tip, labels }) {
    this.cv = canvas; this.g = canvas.getContext("2d", { willReadFrequently: true });
    this.store = store; this.player = player; this.labels = labels; this.tip = tip;
    this.expanded = !!storage.get("fl_lanes", false);
    let scrub = false, downX = 0, dragged = false;
    // Press: jump to the labelled frame under/near the pointer (exact frame, no hunting). Dragging past a few pixels scrubs freely.
    canvas.addEventListener("pointerdown", e => { scrub = true; dragged = false; downX = e.clientX; canvas.setPointerCapture(e.pointerId); player.pause(); player.seek(this.snap(e.clientX, e.clientY).frame); });
    canvas.addEventListener("pointermove", e => {
      if (scrub && (dragged || Math.abs(e.clientX - downX) > 4)) { dragged = true; player.seek(this.frameAt(e.clientX)); }
      this.#hover(e);
    });
    canvas.addEventListener("pointerup", () => scrub = false);
    canvas.addEventListener("pointerleave", () => { if (tip) tip.style.opacity = 0; });
    store.on("change", () => { this.dirty = true; });
    labels?.on("change", () => { this.dirty = true; });
    this.#applyHeight();
  }
  /** The track always starts after the same label column, in every mode, so the start and end of the video never move. */
  get gutter() { return GUTTER; }
  get lanes() { return this.#lanes; }
  /** Extra lane for search results: { label, color, spans: [[startFrame, endFrame, verdict]] } or null. */
  setOverlay(o) { this.overlay = o; this.dirty = true; if (this.expanded) this.#applyHeight(); }
  get #laneCount() { return this.#lanes.length + (this.overlay ? 1 : 0); }
  toggle() { this.setExpanded(!this.expanded); }
  setExpanded(on) { this.expanded = on; storage.set("fl_lanes", on); this.dirty = true; this.#applyHeight(); }

  #sortedFrames = null; #sortedVersion = -1;
  /** Ascending frames that carry a box (cached until the boxes change). */
  #labelledFrames() {
    if (this.#sortedVersion !== this.store.version || !this.#sortedFrames) {
      this.#sortedFrames = [...this.store.index.byFrame.keys()].sort((a, b) => a - b); this.#sortedVersion = this.store.version;
    }
    return this.#sortedFrames;
  }
  /** The frame to jump to for a pointer position: the nearest labelled frame within SNAP_PX pixels, else the exact frame under
   *  the pointer. With species lanes open, only the lane under the pointer counts. */
  snap(clientX, clientY = 0) {
    const raw = this.frameAt(clientX), r = this.cv.getBoundingClientRect(), N = this.player.frameCount;
    const tolerance = SNAP_PX * N / Math.max(1, r.width - this.gutter);
    let frames = null;
    if (this.expanded) { const lane = this.#lanes[Math.floor((clientY - r.top) / LANE_H)]; if (lane) frames = [...lane.frames].sort((a, b) => a - b); }
    const hit = nearestFrame(frames ?? this.#labelledFrames(), raw, tolerance);
    return { frame: hit ?? raw, onLabel: hit !== null };
  }

  frameAt(clientX) {
    const r = this.cv.getBoundingClientRect(), g = this.gutter, N = this.player.frameCount;
    return Math.floor(Math.max(0, Math.min(.9999, (clientX - r.left - g) / Math.max(1, r.width - g))) * N);
  }
  resize(dpr) { this.dpr = dpr; this.cv.width = this.cv.clientWidth * dpr; this.cv.height = this.cv.clientHeight * dpr; this.dirty = true; }

  #applyHeight() {
    const want = this.expanded ? Math.max(COLLAPSED_H, this.#laneCount * LANE_H + 8) : COLLAPSED_H;
    if (want === this.#h && this.cv.style.height) return;
    this.#h = want; this.cv.style.height = want + "px";
    if (this.dpr) this.resize(this.dpr);
  }

  #hover(e) {
    const tip = this.tip; if (!tip) return;
    const r = this.cv.getBoundingClientRect(), sn = this.snap(e.clientX, e.clientY), f = sn.frame;
    let text = `frame ${f} · ${(f / this.player.fps).toFixed(2)}s${sn.onLabel ? " · labelled — click to jump here" : ""}`;
    if (this.expanded) {
      const idx = Math.floor((e.clientY - r.top) / LANE_H);
      if (this.overlay && idx === this.#lanes.length) {
        const secs = this.overlay.spans.reduce((a, s) => a + (s[1] - s[0]) / this.player.fps, 0);
        tip.textContent = `${this.overlay.label} · ${this.overlay.spans.length} scene${this.overlay.spans.length === 1 ? "" : "s"} · ${fmtSpan(secs)} on screen`;
        tip.style.left = `${Math.max(60, Math.min(r.width - 60, e.clientX - r.left))}px`; tip.style.opacity = 1; return;
      }
      const lane = this.#lanes[idx];
      if (lane) { const n = this.store.index.boxesAt(f).filter(b => b.label === lane.name).length; text = `${lane.name} · ${text} · ${n ? "on screen" : "not here"} · ${fmtSpan(lane.seconds)} total`; }
    }
    tip.textContent = text; tip.style.left = `${Math.max(60, Math.min(r.width - 60, e.clientX - r.left))}px`; tip.style.opacity = 1;
  }

  render() {
    const { g, cv } = this, W = cv.width, H = cv.height, N = this.player.frameCount, d = this.dpr || 1;
    if (this.dirty || this.#w !== W) {
      this.dirty = false; this.#w = W;
      if (this.expanded) {
        this.#lanes = buildLanes(this.store, this.labels?.labels.map(l => l.name) ?? [], n => this.labels?.colorOf(n) ?? "#2ec4b6", this.player.fps);
        const want = Math.max(COLLAPSED_H, this.#laneCount * LANE_H + 8);
        if (want !== this.#h) { this.#applyHeight(); return; }                       // canvas resized: draw next frame
      }
      g.setTransform(1, 0, 0, 1, 0, 0); g.clearRect(0, 0, W, H);
      this.expanded ? this.#drawLanes(W, H, N, d) : this.#drawCombined(W, H, N, d);
      this.#img = g.getImageData(0, 0, W, H);
    } else if (this.#img) g.putImageData(this.#img, 0, 0);
    const x0 = this.gutter * d, px = x0 + this.player.frame / N * (W - x0);
    g.fillStyle = "#fff"; g.fillRect(Math.floor(px) - d, 0, 2 * d, H);
  }

  #drawOverlayBars(y, h, W, N, x0, d) {                                           // similar-scene spans, hatched so they read as "suggested"
    const g = this.g, c = this.overlay.color;
    for (const [a, b, verdict, selected] of this.overlay.spans) {
      if (verdict === "reject") continue;
      const x = x0 + a / N * (W - x0), w = Math.max(2 * d, (b - a) / N * (W - x0));
      g.fillStyle = selected ? c + "cc" : verdict === "accept" ? "#7cf7b0" : c + "55"; g.fillRect(x, y, w, h);
      g.strokeStyle = selected ? "#fff" : verdict === "accept" ? "#7cf7b0" : c; g.lineWidth = (selected ? 2 : 1) * d; g.strokeRect(x + d / 2, y + d / 2, Math.max(1, w - d), h - d);
    }
  }

  /** The label column: the same in every mode. Names what the strip shows; nothing is ever written on the track itself. */
  #drawGutter(G, H, d, title, seconds) {
    const g = this.g;
    g.save(); g.beginPath(); g.rect(0, 0, G - 6 * d, H); g.clip();
    g.textBaseline = "middle"; g.font = `600 ${11 * d}px Inter, system-ui, sans-serif`;
    g.fillStyle = "#dbe9f1"; g.fillText(title, 14 * d, seconds == null ? H / 2 : H / 2 - 7 * d);
    if (seconds != null) { g.fillStyle = "#6f93a8"; g.fillText(fmtSpan(seconds), 14 * d, H / 2 + 8 * d); }
    g.restore();
    g.fillStyle = "rgba(120,200,230,.18)"; g.fillRect(G - d, 0, d, H);                        // divider between labels and track
  }

  #drawCombined(W, H, N, d) {
    const g = this.g, G = GUTTER * d, span = W - G;
    g.fillStyle = "#2ec4b633";
    for (const kfs of this.store.index.tracks.values())
      for (const [a, b] of this.store.interpolator.spans(kfs))
        if (b.frame - a.frame > 1) g.fillRect(G + a.frame / N * span, H * .25, Math.max(1, (b.frame - a.frame) / N * span), H * .5);
    const dens = new Float32Array(Math.ceil(W) + 1);
    for (const [f, bs] of this.store.index.byFrame) dens[Math.floor(G + f / N * span)] += bs.length;
    dens.forEach((n, x) => { if (n) { g.fillStyle = `hsl(172 70% ${35 + Math.min(35, n * 6)}%)`; g.fillRect(x, H * .15, Math.max(1, d), H * .7); } });
    if (this.overlay) this.#drawOverlayBars(H - 8 * d, 6 * d, W, N, G, d);        // thin strip along the bottom
    this.#drawGutter(G, H, d, "All species", this.store.screenTime(this.player.fps));
  }

  #drawLanes(W, H, N, d) {
    const g = this.g, G = GUTTER * d, lh = LANE_H * d, span = W - G;
    if (!this.#lanes.length && !this.overlay) { this.#drawGutter(G, H, d, "All species", null); return; }   // nothing labelled yet: an empty track, no text on it
    g.font = `600 ${11 * d}px Inter, system-ui, sans-serif`; g.textBaseline = "middle";
    this.#lanes.forEach((l, i) => {
      const y = 4 * d + i * lh;
      g.fillStyle = i % 2 ? "rgba(255,255,255,.035)" : "rgba(255,255,255,.015)"; g.fillRect(0, y, W, lh);
      // gutter: colour dot, name, count
      g.fillStyle = l.color; g.beginPath(); g.arc(12 * d, y + lh / 2, 4 * d, 0, 7); g.fill();
      g.save(); g.beginPath(); g.rect(22 * d, y, G - 26 * d, lh); g.clip();
      g.fillStyle = "#dbe9f1"; g.fillText(l.name.replace(/\s*\(.*\)/, ""), 22 * d, y + lh / 2 + d);
      g.fillStyle = "#6f93a8"; g.textAlign = "right"; g.fillText(fmtSpan(l.seconds), G - 6 * d, y + lh / 2 + d); g.textAlign = "left"; g.restore();
      // interpolated spans (soft) and keyframes (solid), in the species colour
      g.fillStyle = l.color + "44";
      for (const [a, b] of l.spans) g.fillRect(G + a / N * span, y + lh * .3, Math.max(1, (b - a) / N * span), lh * .4);
      g.fillStyle = l.color;
      const seen = new Set();
      for (const f of l.frames) { const x = Math.floor(G + f / N * span); if (!seen.has(x)) { seen.add(x); g.fillRect(x, y + lh * .15, Math.max(1, d), lh * .7); } }
    });
    if (this.overlay) {                                                              // the search-results lane, below the species lanes
      const i = this.#lanes.length, y = 4 * d + i * lh, secs = this.overlay.spans.reduce((a, s) => a + (s[1] - s[0]) / this.player.fps, 0);
      g.fillStyle = "rgba(255,209,102,.06)"; g.fillRect(0, y, W, lh);
      g.fillStyle = this.overlay.color; g.beginPath(); g.arc(12 * d, y + lh / 2, 4 * d, 0, 7); g.fill();
      g.save(); g.beginPath(); g.rect(22 * d, y, G - 26 * d, lh); g.clip();
      g.fillStyle = "#dbe9f1"; g.fillText(this.overlay.label, 22 * d, y + lh / 2 + d);
      g.fillStyle = "#6f93a8"; g.textAlign = "right"; g.fillText(fmtSpan(secs), G - 6 * d, y + lh / 2 + d); g.textAlign = "left"; g.restore();
      this.#drawOverlayBars(y + lh * .18, lh * .64, W, N, G, d);
    }
    g.fillStyle = "rgba(120,200,230,.18)"; g.fillRect(G - d, 0, d, H);                        // gutter divider
  }
}
