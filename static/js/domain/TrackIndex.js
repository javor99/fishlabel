/** Read-optimised lookup structures over a list of boxes. Rebuilt whenever the list changes. */
export class TrackIndex {
  constructor(boxes) {
    this.byFrame = new Map(); this.tracks = new Map();
    for (const b of boxes) {
      (this.byFrame.get(b.frame) ?? this.byFrame.set(b.frame, []).get(b.frame)).push(b);
      (this.tracks.get(b.track) ?? this.tracks.set(b.track, []).get(b.track)).push(b);
    }
    for (const a of this.tracks.values()) a.sort((p, q) => p.frame - q.frame);
  }
  boxesAt(frame) { return this.byFrame.get(frame) ?? []; }
  keyframes(track) { return this.tracks.get(track) ?? []; }
}
