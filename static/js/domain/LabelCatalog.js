import { Emitter } from "../events.js";

const PALETTE = ["#4cc9f0", "#f15bb5", "#9ef01a", "#ff9f1c", "#00bbf9", "#fee440", "#c77dff", "#80ed99", "#ff6d00", "#48bfe3", "#e5989b", "#b5e48c"];

/** Species list + which one is active for new boxes. */
export class LabelCatalog extends Emitter {
  constructor(labels) { super(); this.labels = labels; this.active = labels[0]?.name ?? null; }
  colorOf(name) { return this.labels.find(l => l.name === name)?.color ?? "#aab"; }
  has(name) { return this.labels.some(l => l.name === name); }
  /** Existing species whose name equals one of `names` (case, plural and "(unidentified)" notes ignored), else null.
   *  Earlier names are more specific, so they win. Deliberately NOT fuzzy: "clownfish" must not collapse into "Fish". */
  match(names) {
    const n = s => s.toLowerCase().replace(/\(.*?\)/g, " ").replace(/[^a-z0-9 ]/g, " ").trim().split(/\s+/).map(w => w.length > 3 ? w.replace(/s$/, "") : w).join(" ");
    for (const name of names) { const hit = this.labels.find(l => n(l.name) === n(name)); if (hit) return hit.name; }
    return null;
  }
  /** A new species name + a colour not used yet, from the AI's most specific name. */
  suggest(names) {
    const name = names[0].charAt(0).toUpperCase() + names[0].slice(1);
    const used = new Set(this.labels.map(l => l.color.toLowerCase()));
    return { name, color: PALETTE.find(c => !used.has(c)) || PALETTE[this.labels.length % PALETTE.length] };
  }
  setActive(name) { this.active = name; this.emit("change"); }
  replace(labels, renames = {}) {
    this.labels = labels;
    if (renames[this.active]) this.active = renames[this.active];
    if (!this.has(this.active)) this.active = labels[0]?.name ?? null;
    this.emit("change");
  }
}
