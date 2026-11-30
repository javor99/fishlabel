import { Emitter } from "../events.js";

/** Species list + which one is active for new boxes. */
export class LabelCatalog extends Emitter {
  constructor(labels) { super(); this.labels = labels; this.active = labels[0]?.name ?? null; }
  colorOf(name) { return this.labels.find(l => l.name === name)?.color ?? "#aab"; }
  has(name) { return this.labels.some(l => l.name === name); }
  setActive(name) { this.active = name; this.emit("change"); }
  replace(labels, renames = {}) {
    this.labels = labels;
    if (renames[this.active]) this.active = renames[this.active];
    if (!this.has(this.active)) this.active = labels[0]?.name ?? null;
    this.emit("change");
  }
}
