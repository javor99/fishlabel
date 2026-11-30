import { Emitter } from "../events.js";

/** The currently selected track (selection follows the fish, not a single frame's box). */
export class Selection extends Emitter {
  track = null;
  set(track) { if (track !== this.track) { this.track = track; this.emit("change", track); } }
  clear() { this.set(null); }
}
