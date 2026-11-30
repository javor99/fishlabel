import { fmtSpan } from "../ui/format.js";

/** Pure planning of what a species-editor save changes. `items` carry `orig` (the name they had when the editor opened). */
export function planLabelChanges(original, items) {
  const kept = new Map(items.filter(i => i.orig).map(i => [i.orig, i]));
  const removed = original.map(l => l.name).filter(n => !kept.has(n));
  const renamed = items.filter(i => i.orig && i.name.trim() && i.orig !== i.name.trim()).map(i => ({ from: i.orig, to: i.name.trim() }));
  return { removed, renamed };
}

/** Human sentence for the confirmation: what deleting these species also removes. */
export function describeRemoval(removed, usage, localSeconds) {
  const parts = removed.map(n => ({ n, s: usage[n]?.seconds ?? localSeconds[n] ?? 0, videos: usage[n]?.videos ?? 0 })).filter(p => p.s > 0);
  if (!parts.length) return null;
  const total = parts.reduce((a, p) => a + p.s, 0);
  const list = parts.map(p => `“${p.n}” (${fmtSpan(p.s)} on screen${p.videos > 1 ? `, in ${p.videos} videos` : ""})`).join(", ");
  return `Delete ${removed.length === 1 ? "this species" : "these species"} and remove ${fmtSpan(total)} of labelled footage from your videos?\n\n${list}\n\nThis cannot be undone.`;
}
