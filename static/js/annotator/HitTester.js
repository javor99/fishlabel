import { handlesFor } from "./geometry.js";

export class HitTester {
  constructor(viewport, store, player) { this.vp = viewport; this.store = store; this.player = player; }
  handle(box, sx, sy) {
    const s = this.vp.scale, { entries, hit } = handlesFor(box.w * s, box.h * s);
    for (const [name, [fx, fy]] of entries) {
      const p = this.vp.toScreen({ x: box.x + box.w * fx, y: box.y + box.h * fy });
      if (Math.abs(sx - p.x) <= hit && Math.abs(sy - p.y) <= hit) return name;
    }
    return null;
  }
  /** Smallest box under the point (so small fish inside big ones stay selectable). */
  box(v) {
    const tol = 3 / this.vp.scale; let best = null;
    for (const b of this.store.visibleAt(this.player.frame))
      if (v.x >= b.x - tol && v.x <= b.x + b.w + tol && v.y >= b.y - tol && v.y <= b.y + b.h + tol && (!best || b.w * b.h < best.w * best.h)) best = b;
    return best;
  }
}
