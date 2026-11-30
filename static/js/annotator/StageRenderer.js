import { handlesFor } from "./geometry.js";
import { fmtTime } from "../util.js";

/** Draws boxes, handles, guides over the video. Pure view: reads state, mutates nothing. */
export class StageRenderer {
  constructor({ canvas, video, viewport, store, player, selection, labels, interaction, assist, similar }) {
    Object.assign(this, { cv: canvas, video, vp: viewport, store, player, selection, labels, interaction, assist, similar });
    this.g = canvas.getContext("2d");
  }
  resize(w, h, dpr) { this.cv.width = w * dpr; this.cv.height = h * dpr; this.vp.resize(w, h, dpr); }
  render() {
    const { vp, g, video } = this, o = vp.origin;
    Object.assign(video.style, { left: o.x + "px", top: o.y + "px", width: vp.W * o.s + "px", height: vp.H * o.s + "px" });
    g.setTransform(vp.dpr, 0, 0, vp.dpr, 0, 0); g.clearRect(0, 0, vp.cw, vp.ch);
    g.font = "12px system-ui"; g.textBaseline = "top";
    for (const b of this.store.visibleAt(this.player.frame)) this.#box(b, o);
    this.interaction.tool?.preview(g);
    this.#pendingMarker();
    this.#suggestion(o);
    this.#crosshair();
  }
  #box(b, o) {
    const g = this.g, x = o.x + b.x * o.s, y = o.y + b.y * o.s, w = b.w * o.s, h = b.h * o.s;
    const c = this.labels.colorOf(b.label), sel = b.track === this.selection.track;
    g.lineWidth = sel ? 3 : 2; g.strokeStyle = c; g.setLineDash(b.ghost ? [6, 4] : []);
    if (sel) { g.shadowColor = c; g.shadowBlur = 18; }
    g.fillStyle = c + (sel ? "30" : "14"); g.fillRect(x, y, w, h); g.strokeRect(x, y, w, h); g.setLineDash([]); g.shadowBlur = 0;
    const text = `${b.label.replace(/\s*\(.*\)/, "")} #${b.track}${b.auto ? " ✦" : ""}${b.end ? " ■" : ""}`, tw = g.measureText(text).width + 12, ty = y - 21 < 0 ? y + 2 : y - 21;
    g.globalAlpha = b.ghost ? .75 : 1; g.fillStyle = c; g.beginPath(); (g.roundRect ? g.roundRect(x, ty, tw, 19, 6) : g.rect(x, ty, tw, 19)); g.fill(); g.globalAlpha = 1;
    g.fillStyle = "#03121c"; g.fillText(text, x + 6, ty + 3);
    if (!sel) return;
    g.fillStyle = "#fff"; g.strokeStyle = "#000"; g.lineWidth = 1;
    const { entries, size } = handlesFor(w, h), r = size / 2;
    for (const [, [fx, fy]] of entries) { g.fillRect(x + w * fx - r, y + h * fy - r, size, size); g.strokeRect(x + w * fx - r, y + h * fy - r, size, size); }
  }
  #suggestion(o) {         // the box "Find similar" suggests for the selected scene: gold, dashed, labelled
    const sg = this.similar?.suggestion(this.player.frame / this.player.fps); if (!sg) return;
    const g = this.g, [bx, by, bw, bh] = sg.box, x = o.x + bx * o.s, y = o.y + by * o.s, w = bw * o.s, h = bh * o.s, t = performance.now() / 1000;
    g.save(); g.shadowColor = "#ffd166"; g.shadowBlur = 14 + 6 * Math.sin(t * 4);
    g.fillStyle = "rgba(255,209,102,.14)"; g.fillRect(x, y, w, h);
    g.strokeStyle = "#ffd166"; g.lineWidth = 3; g.setLineDash([10, 6]); g.lineDashOffset = -t * 18; g.strokeRect(x, y, w, h); g.restore();
    g.font = "600 12px system-ui";                                                  // set BEFORE measuring, or the tag is too narrow
    const text = `Suggested: ${sg.label.replace(/\s*\(.*\)/, "")}`, tw = g.measureText(text).width + 16, ty = y - 24 < 0 ? y + 2 : y - 24;
    g.fillStyle = "#ffd166"; g.beginPath(); (g.roundRect ? g.roundRect(x, ty, tw, 21, 7) : g.rect(x, ty, tw, 21)); g.fill();
    g.fillStyle = "#2a1c00"; g.fillText(text, x + 8, ty + 4);
  }
  #pendingMarker() {       // pulsing ring where the user clicked while SAM is thinking
    const m = this.assist?.pending; if (!m || m.frame !== this.player.frame) return;
    const p = this.vp.toScreen(m), t = performance.now() / 1000, g = this.g;
    g.save(); g.shadowColor = "#5ee7ff"; g.shadowBlur = 16; g.lineCap = "round";
    for (let i = 0; i < 2; i++) {                                        // two expanding ripples
      const k = (t * .9 + i * .5) % 1; g.strokeStyle = `rgba(94,231,255,${.8 * (1 - k)})`; g.lineWidth = 2;
      g.beginPath(); g.arc(p.x, p.y, 8 + 34 * k, 0, 7); g.stroke();
    }
    g.strokeStyle = "#5ee7ff"; g.lineWidth = 3.5; g.beginPath(); g.arc(p.x, p.y, 14, t * 6, t * 6 + 4.2); g.stroke();   // scanning arc
    g.fillStyle = "#fff"; g.beginPath(); g.arc(p.x, p.y, 3, 0, 7); g.fill(); g.restore();
  }
  #crosshair() {
    const m = this.interaction.mouse, { g, vp } = this;
    if (!m || this.interaction.tool || this.interaction.spaceHeld) return;
    g.strokeStyle = "#ffffff40"; g.lineWidth = 1; g.beginPath();
    g.moveTo(m.sx, 0); g.lineTo(m.sx, vp.ch); g.moveTo(0, m.sy); g.lineTo(vp.cw, m.sy); g.stroke();
  }
}
