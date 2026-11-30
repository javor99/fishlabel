/** Living ocean backdrop: drifting light shafts + marine snow. Pauses when hidden; honours reduced-motion. */
export class Ocean {
  #raf = 0; #t0 = performance.now(); #parts = []; #on = false;
  constructor(canvas) {
    this.cv = canvas; this.g = canvas.getContext("2d");
    this.reduced = matchMedia("(prefers-reduced-motion: reduce)").matches;
    addEventListener("resize", () => this.#size());
    document.addEventListener("visibilitychange", () => document.hidden ? this.stop() : this.#on && this.start());
    this.#size();
  }
  #size() {
    const d = Math.min(devicePixelRatio || 1, 1.5);
    this.w = innerWidth; this.h = innerHeight; this.cv.width = this.w * d; this.cv.height = this.h * d; this.d = d;
    const n = Math.round(Math.min(90, this.w * this.h / 24000));
    this.#parts = Array.from({ length: n }, () => ({ x: Math.random() * this.w, y: Math.random() * this.h, r: .5 + Math.random() * 1.8, v: 4 + Math.random() * 14, s: Math.random() * 6.28, a: .15 + Math.random() * .45 }));
  }
  start() { this.#on = true; if (!this.#raf) this.#raf = requestAnimationFrame(t => this.#frame(t)); }
  stop() { cancelAnimationFrame(this.#raf); this.#raf = 0; }
  #frame(now) {
    this.#raf = requestAnimationFrame(t => this.#frame(t));
    const g = this.g, w = this.w, h = this.h, t = (now - this.#t0) / 1000, k = this.reduced ? 0 : 1;
    g.setTransform(this.d, 0, 0, this.d, 0, 0); g.clearRect(0, 0, w, h);
    // light shafts
    g.globalCompositeOperation = "lighter";
    for (let i = 0; i < 5; i++) {
      const x = w * (.1 + i * .21) + Math.sin(t * .25 * k + i * 1.7) * 90, sway = Math.sin(t * .18 * k + i) * 60, wd = 110 + i * 34;
      const gr = g.createLinearGradient(x, 0, x + sway, h * .95);
      gr.addColorStop(0, "rgba(120,230,255,.13)"); gr.addColorStop(.55, "rgba(60,180,220,.04)"); gr.addColorStop(1, "rgba(0,0,0,0)");
      g.fillStyle = gr; g.beginPath(); g.moveTo(x - wd * .2, 0); g.lineTo(x + wd, 0); g.lineTo(x + sway + wd * 2.2, h * .95); g.lineTo(x + sway - wd * .6, h * .95); g.closePath(); g.fill();
    }
    // marine snow
    for (const p of this.#parts) {
      p.y -= p.v * .016 * k; p.x += Math.sin(t * .6 + p.s) * .14 * k;
      if (p.y < -4) { p.y = h + 4; p.x = Math.random() * w; }
      g.fillStyle = `rgba(190,240,255,${p.a * (.6 + .4 * Math.sin(t * 1.2 + p.s))})`; g.beginPath(); g.arc(p.x, p.y, p.r, 0, 6.283); g.fill();
    }
    g.globalCompositeOperation = "source-over";
  }
}
