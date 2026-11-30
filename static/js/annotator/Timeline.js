import { fmtTime, storage } from "../util.js";
import { fmtSpan } from "../ui/format.js";

export const LANE_H = 22, GUTTER = 124, COLLAPSED_H = 46;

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
  dirty = true; #img = null; #w = 0; #h = COLLAPSED_H; #lanes = [];
  constructor(canvas, { store, player, tip, labels }) {
    this.cv = canvas; this.g = canvas.getContext("2d", { willReadFrequently: true });
    this.store = store; this.player = player; this.labels = labels; this.tip = tip;
    this.expanded = !!storage.get("fl_lanes", false);
    let scrub = false;
    const seek = e => player.seek(this.frameAt(e.clientX));
    canvas.addEventListener("pointerdown", e => { scrub = true; canvas.setPointerCapture(e.pointerId); player.pause(); seek(e); });
    canvas.addEventListener("pointermove", e => { if (scrub) seek(e); this.#hover(e); });
    canvas.addEventListener("pointerup", () => scrub = false);
    canvas.addEventListener("pointerleave", () => { if (tip) tip.style.opacity = 0; });
    store.on("change", () => { this.dirty = true; });
    labels?.on("change", () => { this.dirty = true; });
    this.#applyHeight();
  }
  get gutter() { return this.expanded ? GUTTER : 0; }
  get lanes() { return this.#lanes; }
  get #laneCount() { return this.#lanes.length; }
  toggle() { this.setExpanded(!this.expanded); }
  setExpanded(on) { this.expanded = on; storage.set("fl_lanes", on); this.dirty = true; this.#applyHeight(); }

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
    const r = this.cv.getBoundingClientRect(), f = this.frameAt(e.clientX);
    let text = `frame ${f} · ${(f / this.player.fps).toFixed(2)}s`;
    if (this.expanded) {
      const idx = Math.floor((e.clientY - r.top) / LANE_H);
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

  #drawCombined(W, H, N, d) {
    const g = this.g;
    g.fillStyle = "#2ec4b633";
    for (const kfs of this.store.index.tracks.values())
      for (const [a, b] of this.store.interpolator.spans(kfs))
        if (b.frame - a.frame > 1) g.fillRect(a.frame / N * W, H * .25, Math.max(1, (b.frame - a.frame) / N * W), H * .5);
    const dens = new Float32Array(Math.ceil(W) + 1);
    for (const [f, bs] of this.store.index.byFrame) dens[Math.floor(f / N * W)] += bs.length;
    dens.forEach((n, x) => { if (n) { g.fillStyle = `hsl(172 70% ${35 + Math.min(35, n * 6)}%)`; g.fillRect(x, H * .15, Math.max(1, d), H * .7); } });
  }

  #drawLanes(W, H, N, d) {
    const g = this.g, G = GUTTER * d, lh = LANE_H * d, span = W - G;
    if (!this.#lanes.length) { g.fillStyle = "#8aa5b6"; g.font = `${12 * d}px Inter, system-ui, sans-serif`; g.textBaseline = "middle"; g.fillText("No boxes yet — draw or click something", 14 * d, H / 2); return; }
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
    g.fillStyle = "rgba(120,200,230,.18)"; g.fillRect(G - d, 0, d, H);                        // gutter divider
  }
}
