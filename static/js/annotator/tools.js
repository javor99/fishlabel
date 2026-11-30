import { clamp } from "../util.js";
import { HANDLE_CURSORS } from "./geometry.js";

/**
 * Gesture strategies. InteractionController picks one on pointer-down and forwards
 * move/up to it; each tool encapsulates exactly one kind of drag (SRP / OCP).
 * `ctx` = { store, viewport, selection, labels, player }
 */
class Tool {
  constructor(ctx, start) { this.ctx = ctx; this.start = start; }
  move(_p) {} up() {} preview(_g) {}
  get cursor() { return "default"; }
}

export class PanTool extends Tool {
  constructor(ctx, start) { super(ctx, start); this.px = ctx.viewport.panX; this.py = ctx.viewport.panY; }
  get cursor() { return "grabbing"; }
  move(p) { this.ctx.viewport.panX = this.px + p.sx - this.start.sx; this.ctx.viewport.panY = this.py + p.sy - this.start.sy; }
}

export class DrawTool extends Tool {
  constructor(ctx, start) { super(ctx, start); this.cur = start; }
  get cursor() { return "crosshair"; }
  move(p) { this.cur = p; }
  up() {
    const { store, viewport: vp, selection, labels, player } = this.ctx;
    const a = vp.clampToVideo(this.start), b = vp.clampToVideo(this.cur);
    const x = Math.min(a.x, b.x), y = Math.min(a.y, b.y), w = Math.abs(a.x - b.x), h = Math.abs(a.y - b.y);
    if (w * vp.scale < 6 || h * vp.scale < 6) {                 // a click, not a drag
      if (this.ctx.assist?.enabled && vp.isInside(this.start)) this.ctx.assist.requestAt(player.frame, this.start);
      return;
    }
    if (!labels.active) return;
    selection.set(store.create(player.frame, { x, y, w, h }, labels.active).track);
  }
  preview(g) {
    const vp = this.ctx.viewport, a = vp.toScreen(this.start), b = vp.toScreen(this.cur);
    g.strokeStyle = this.ctx.labels.colorOf(this.ctx.labels.active); g.lineWidth = 2; g.setLineDash([5, 3]);
    g.strokeRect(a.x, a.y, b.x - a.x, b.y - a.y); g.setLineDash([]);
  }
}

/** Shared lifecycle for tools that edit an existing box (starts only after a few px of movement). */
class EditTool extends Tool {
  constructor(ctx, start, box) { super(ctx, start); this.ref = box; this.box = null; }
  move(p) {
    const { store, viewport: vp } = this.ctx;
    if (!this.box) {
      const a = vp.toScreen(this.start);
      if (Math.hypot(p.sx - a.x, p.sy - a.y) < 3) return;
      store.beginEdit();
      this.orig = { x: this.ref.x, y: this.ref.y, w: this.ref.w, h: this.ref.h };
      this.box = store.materialize(this.ref);
    }
    this.apply(p, this.orig, this.box);
    store.touch(true);
  }
  up() { if (this.box) this.ctx.store.endEdit(); }
}

export class MoveTool extends EditTool {
  get cursor() { return "move"; }
  apply(p, o, b) {
    const { W, H } = this.ctx.viewport;
    b.x = clamp(o.x + p.x - this.start.x, 0, W - o.w); b.y = clamp(o.y + p.y - this.start.y, 0, H - o.h);
  }
}

export class ResizeTool extends EditTool {
  constructor(ctx, start, box, handle) { super(ctx, start, box); this.handle = handle; }
  get cursor() { return HANDLE_CURSORS[this.handle]; }
  apply(p, o, b) {
    const { viewport: vp } = this.ctx, q = vp.clampToVideo(p), h = this.handle;
    let x1 = o.x, y1 = o.y, x2 = o.x + o.w, y2 = o.y + o.h;
    if (h.includes("w")) x1 = q.x; if (h.includes("e")) x2 = q.x;
    if (h.includes("n")) y1 = q.y; if (h.includes("s")) y2 = q.y;
    b.x = Math.min(x1, x2); b.y = Math.min(y1, y2); b.w = Math.abs(x2 - x1); b.h = Math.abs(y2 - y1);
  }
}
