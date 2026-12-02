/** Plain-language helpers for the "Find similar" panel. Pure, so they are unit-tested. */

/** "Strong match" / "Likely match" / "Weak guess" - relative to the strictness presets, not a raw cosine number. */
export function matchStrength(score, presets) {
  if (!presets) return { text: `${Math.round(score * 100)}% match`, tone: "likely" };
  if (score >= presets.strict.threshold) return { text: "Strong match", tone: "strong" };
  if (score >= presets.balanced.threshold) return { text: "Likely match", tone: "likely" };
  return { text: "Weak guess", tone: "weak" };
}
