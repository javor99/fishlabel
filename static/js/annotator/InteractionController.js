import { HANDLE_CURSORS } from "./geometry.js";
import { HitTester } from "./HitTester.js";
import { DrawTool, MoveTool, PanTool, ResizeTool } from "./tools.js";

/** Translates pointer events on the canvas into tool gestures. */
export class InteractionController {
  tool = null; mouse = null; spaceHeld = false;
  constructor(canvas, ctx) {
    this.cv = canvas; this.ctx = ctx; this.hit = new HitTester(ctx.viewport, ctx.store, ctx.player);
    canvas.addEventListener("pointerdown", e => this.#down(e));
    canvas.addEventListener("pointermove", e => this.#move(e));
    canvas.addEventListener("pointerup", () => this.#up());
    canvas.addEventListener("pointercancel", () => this.#up());
    canvas.addEventListener("pointerleave", () => { this.mouse = null; });
    canvas.addEventListener("contextmenu", e => e.preventDefault());
    canvas.addEventListener("wheel", e => { e.preventDefault(); const p = this.#pt(e); ctx.viewport.zoomAt(p.sx, p.sy, Math.exp(-e.deltaY * .0015)); }, { passive: false });
  }
  #pt(e) {
    const r = this.cv.getBoundingClientRect(), sx = e.clientX - r.left, sy = e.clientY - r.top;
    return { sx, sy, ...this.ctx.viewport.toVideo(sx, sy) };
  }
  #down(e) {
    const { viewport, selection, player, store } = this.ctx, p = this.#pt(e);
    this.cv.setPointerCapture(e.pointerId);
    if (e.button === 1 || e.button === 2 || this.spaceHeld) { this.tool = new PanTool(this.ctx, p); return; }
    if (e.button !== 0) return;
    player.pause();
    if (store.readOnly) { const b = this.hit.box(p); b ? selection.set(b.track) : selection.clear(); return; }   // look, select, pan - never edit
    const sel = selection.track != null ? store.find(selection.track, player.frame) : null;
    const handle = sel && this.hit.handle(sel, p.sx, p.sy);
    if (handle) { this.tool = new ResizeTool(this.ctx, p, sel, handle); return; }
    const box = !e.shiftKey && this.hit.box(p);
    if (box) { selection.set(box.track); this.tool = new MoveTool(this.ctx, p, box); return; }
    selection.clear(); this.tool = new DrawTool(this.ctx, p);
  }
  #move(e) {
    const p = this.#pt(e); this.mouse = p;
    if (this.tool) { this.tool.move(p); return; }
    const { selection, store, player } = this.ctx, sel = selection.track != null ? store.find(selection.track, player.frame) : null;
    const h = sel && this.hit.handle(sel, p.sx, p.sy);
    this.cv.style.cursor = this.spaceHeld ? "grab" : h ? HANDLE_CURSORS[h] : this.hit.box(p) && !e.shiftKey ? "move" : "crosshair";
  }
  #up() { const t = this.tool; this.tool = null; t?.up(); }
}
