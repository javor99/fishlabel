/** Snapshot-based undo/redo over any JSON-serialisable state. */
export class UndoHistory {
  #undo = []; #redo = [];
  constructor(limit = 60) { this.limit = limit; }
  record(state) { this.#undo.push(JSON.stringify(state)); if (this.#undo.length > this.limit) this.#undo.shift(); this.#redo = []; }
  clear() { this.#undo = []; this.#redo = []; }
  undo(current) { return this.#travel(this.#undo, this.#redo, current); }
  redo(current) { return this.#travel(this.#redo, this.#undo, current); }
  #travel(from, to, current) {
    if (!from.length) return null;
    to.push(JSON.stringify(current));
    return JSON.parse(from.pop());
  }
}
