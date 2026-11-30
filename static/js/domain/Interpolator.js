/** Linear interpolation of a track between two adjacent keyframes. Pure and stateless. */
export class Interpolator {
  constructor(maxGapFrames) { this.maxGap = maxGapFrames; }

  /** Spans [a,b] of consecutive keyframes of a track that are bridged by interpolation. */
  *spans(keyframes) {
    for (let i = 0; i < keyframes.length - 1; i++) {
      const a = keyframes[i], b = keyframes[i + 1];
      if (!a.end && b.frame - a.frame <= this.maxGap) yield [a, b];
    }
  }

  /** Interpolated box at `frame`, or null if the frame is not strictly inside a bridged span. */
  at(keyframes, frame) {
    let lo = 0, hi = keyframes.length - 1, i = -1;
    while (lo <= hi) { const m = (lo + hi) >> 1; if (keyframes[m].frame < frame) { i = m; lo = m + 1; } else hi = m - 1; }
    if (i < 0 || i >= keyframes.length - 1) return null;
    const a = keyframes[i], b = keyframes[i + 1];
    if (a.end || b.frame - a.frame > this.maxGap || b.frame === frame) return null;
    const t = (frame - a.frame) / (b.frame - a.frame), L = k => a[k] + (b[k] - a[k]) * t;
    return { id: null, ghost: true, frame, track: a.track, label: a.label, x: L("x"), y: L("y"), w: L("w"), h: L("h") };
  }
}
