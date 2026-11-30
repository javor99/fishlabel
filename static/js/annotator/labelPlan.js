import { fmtSpan } from "../ui/format.js";

/** Pure planning of what a species-editor save changes. `items` carry `orig` (the name they had when the editor opened). */
export function planLabelChanges(original, items) {
  const kept = new Map(items.filter(i => i.orig).map(i => [i.orig, i]));
  const removed = original.map(l => l.name).filter(n => !kept.has(n));
  const renamed = items.filter(i => i.orig && i.name.trim() && i.orig !== i.name.trim()).map(i => ({ from: i.orig, to: i.name.trim() }));
  return { removed, renamed };
}

/** What deleting these species also removes: null if nothing is lost, else { total seconds, items: [{name, seconds, videos}] }. */
export function removalDetails(removed, usage, localSeconds) {
  const items = removed.map(n => ({ name: n, seconds: usage[n]?.seconds ?? localSeconds[n] ?? 0, videos: usage[n]?.videos ?? 0 })).filter(p => p.seconds > 0);
  return items.length ? { total: items.reduce((a, p) => a + p.seconds, 0), items } : null;
}

/** The same thing as one plain sentence (used where a dialog with a list is not available). */
export function describeRemoval(removed, usage, localSeconds) {
  const lost = removalDetails(removed, usage, localSeconds);
  if (!lost) return null;
  const list = lost.items.map(p => `“${p.name}” (${fmtSpan(p.seconds)} on screen${p.videos > 1 ? `, in ${p.videos} videos` : ""})`).join(", ");
  return `Delete ${removed.length === 1 ? "this species" : "these species"} and remove ${fmtSpan(lost.total)} of labelled footage from your videos?\n\n${list}\n\nThis cannot be undone.`;
}
