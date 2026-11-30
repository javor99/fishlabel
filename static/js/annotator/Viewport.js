import { clamp } from "../util.js";

/** Maps between video-pixel space and screen space (zoom + pan + fit). */
export class Viewport {
  zoom = 1; panX = 0; panY = 0; cw = 0; ch = 0; dpr = 1;
  constructor(videoW, videoH) { this.W = videoW; this.H = videoH; }
  resize(cw, ch, dpr) { Object.assign(this, { cw, ch, dpr }); }
  get scale() { return Math.min(this.cw / this.W, this.ch / this.H) * this.zoom; }
  get origin() { const s = this.scale; return { x: (this.cw - this.W * s) / 2 + this.panX, y: (this.ch - this.H * s) / 2 + this.panY, s }; }
  toVideo(sx, sy) { const o = this.origin; return { x: (sx - o.x) / o.s, y: (sy - o.y) / o.s }; }
  toScreen(p) { const o = this.origin; return { x: o.x + p.x * o.s, y: o.y + p.y * o.s }; }
  reset() { this.zoom = 1; this.panX = this.panY = 0; }
  zoomAt(sx, sy, factor) {
    const p = this.toVideo(sx, sy);
    this.zoom = clamp(this.zoom * factor, 1, 40);
    const s = this.scale;
    this.panX = sx - p.x * s - (this.cw - this.W * s) / 2;
    this.panY = sy - p.y * s - (this.ch - this.H * s) / 2;
    if (this.zoom <= 1.001) this.panX = this.panY = 0;
  }
  isInside(v) { return v.x >= 0 && v.y >= 0 && v.x <= this.W && v.y <= this.H; }
  clampToVideo(v) { return { x: clamp(v.x, 0, this.W), y: clamp(v.y, 0, this.H) }; }
}
