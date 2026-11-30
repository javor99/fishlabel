import { storage } from "../util.js";

/** Brightness/contrast/saturation filter for murky footage (display only; never alters exports). */
export class Enhancer {
  static PRESET = { b: 1.15, c: 1.4, s: 1.3 };
  static NEUTRAL = { b: 1, c: 1, s: 1 };
  constructor(video) { this.video = video; this.v = storage.get("fl_enh", { ...Enhancer.NEUTRAL }); this.apply(); }
  set(v) { this.v = { ...this.v, ...v }; this.apply(); }
  apply() {
    this.video.style.filter = `brightness(${this.v.b}) contrast(${this.v.c}) saturate(${this.v.s})`;
    storage.set("fl_enh", this.v);
  }
}
