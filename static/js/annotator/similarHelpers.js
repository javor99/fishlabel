/** Plain-language helpers for the "Find similar" panel. Pure, so they are unit-tested. */

/** "Strong match" / "Likely match" / "Weak guess" - relative to the strictness presets, not a raw cosine number. */
export function matchStrength(score, presets) {
  if (!presets) return { text: `${Math.round(score * 100)}% match`, tone: "likely" };
  if (score >= presets.strict.threshold) return { text: "Strong match", tone: "strong" };
  if (score >= presets.balanced.threshold) return { text: "Likely match", tone: "likely" };
  return { text: "Weak guess", tone: "weak" };
}

/** The suggested box to draw on the video at time `t`: the nearest matching moment of `scene`, if within half a sampling step. */
export function suggestionAt(scene, t, intervalSeconds) {
  if (!scene?.moments?.length) return null;
  const half = Math.max(0.4, intervalSeconds / 2 + 0.05);
  let best = null;
  for (const m of scene.moments) { const d = Math.abs(m.t - t); if (d <= half && (!best || d < best.d)) best = { ...m, d }; }
  return best ? { box: best.box, score: best.score, t: best.t } : null;
}

/** Index of the moment closest to a time (used to place the box when adding it). */
export function nearestMoment(scene, t) {
  return scene.moments.reduce((a, m) => (Math.abs(m.t - t) < Math.abs(a.t - t) ? m : a), scene.moments[0]);
}

/** Where to jump when a possible match is picked: its FIRST sighting, so you watch the animal appear (not the best-scoring
 *  moment, which can be near the scene's end). */
export function sceneJumpFrame(scene, fps) {
  const t = scene?.moments?.length ? Math.min(...scene.moments.map(m => m.t)) : scene?.start ?? 0;
  return Math.round(t * fps);
}
