import { Emitter } from "../events.js";
import { clamp } from "../util.js";

/** Frame-accurate wrapper over <video>. Events: "frame" (n), "playstate" (bool). */
export class Player extends Emitter {
  frame = 0; playing = false;
  constructor(video, { fps, frameCount, startFrame = 0 }) {
    super();
    this.video = video; this.fps = fps; this.frameCount = frameCount;
    this.frame = clamp(startFrame, 0, frameCount - 1);
    video.muted = true;
    video.addEventListener("loadedmetadata", () => this.seek(this.frame, true));
    video.addEventListener("ended", () => this.pause());
  }
  get time() { return this.frame / this.fps; }
  setSpeed(s) { this.video.playbackRate = s; }
  seek(f, force = false) {
    f = clamp(Math.round(f), 0, this.frameCount - 1);
    if (f === this.frame && !force) return;
    this.frame = f;
    this.video.currentTime = (f + 0.5) / this.fps;   // middle of the frame interval => unambiguous frame
    this.emit("frame", f);
  }
  step(d) { this.pause(); this.seek(this.frame + d); }
  play() {
    if (this.frame >= this.frameCount - 1) this.seek(0);
    this.playing = true; this.video.play(); this.emit("playstate", true); this.#tick();
  }
  pause() { if (!this.playing) return; this.playing = false; this.video.pause(); this.emit("playstate", false); }
  toggle() { this.playing ? this.pause() : this.play(); }
  #tick = () => {
    if (!this.playing) return;
    const f = clamp(Math.floor(this.video.currentTime * this.fps + 1e-6), 0, this.frameCount - 1);
    if (f !== this.frame) { this.frame = f; this.emit("frame", f); }
    requestAnimationFrame(this.#tick);
  };
}
