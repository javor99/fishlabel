/** Data-driven key bindings: add a row to extend, nothing else changes. */
export class KeyboardController {
  constructor({ commands, player, store, interaction, labels, isBlocked, onHelp = () => {}, onLanes = () => {}, onDecide = () => false }) {
    this.onHelp = onHelp; this.onLanes = onLanes; this.onDecide = onDecide;
    this.c = commands; this.player = player; this.store = store; this.interaction = interaction; this.labels = labels; this.isBlocked = isBlocked;
    const step = e => e.shiftKey ? 10 : 1;
    this.bindings = [
      [e => e.code === "Space", () => this.player.toggle()],
      [e => e.key === "ArrowRight", e => this.player.step(step(e))],
      [e => e.key === "ArrowLeft", e => this.player.step(-step(e))],
      [e => e.key === ".", () => this.player.step(1)],
      [e => e.key === ",", () => this.player.step(-1)],
      [e => e.key === "Home", () => this.player.seek(0)],
      [e => e.key === "End", () => this.player.seek(this.player.frameCount - 1)],
      [e => e.key === "0", () => this.c.resetView()],
      [e => /^[1-9]$/.test(e.key), e => { const l = this.labels.labels[+e.key - 1]; if (l) this.c.chooseLabel(l.name); }],
      [e => e.key === "Delete" || e.key === "Backspace", e => this.c.deleteSelected(e.shiftKey)],
      [e => e.key.toLowerCase() === "d", () => this.c.copyToNextFrame()],
      [e => e.key.toLowerCase() === "c", () => this.c.copyFromPrevious()],
      [e => e.key.toLowerCase() === "e", () => this.c.cutTrackHere()],
      [e => e.key === "?", () => this.onHelp()],
      [e => e.key.toLowerCase() === "l", () => this.onLanes()],
      [e => e.key === "Escape", () => { this.c.assist?.cancel(); this.c.selection.clear(); }],
      [e => e.key.toLowerCase() === "s", () => this.c.assist?.toggle()],
      [e => e.key.toLowerCase() === "y" && this.onDecide("accept"), () => {}],   // Find similar: Y = yes, N = no (only when a proposal is on screen)
      [e => e.key.toLowerCase() === "n" && this.onDecide("reject"), () => {}],
      [e => e.key === "Tab", e => this.c.cycleSelection(e.shiftKey ? -1 : 1)],
    ];
    this.modBindings = [
      [e => e.key.toLowerCase() === "z", e => e.shiftKey ? this.store.redo() : this.store.undo()],
      [e => e.key.toLowerCase() === "y", () => this.store.redo()],
    ];
    this.onKeyDown = e => this.#down(e);
    this.onKeyUp = e => { if (e.code === "Space") this.interaction.spaceHeld = false; };
    document.addEventListener("keydown", this.onKeyDown); document.addEventListener("keyup", this.onKeyUp);
  }
  dispose() { document.removeEventListener("keydown", this.onKeyDown); document.removeEventListener("keyup", this.onKeyUp); }
  #down(e) {
    if (this.isBlocked()) return;
    if (e.target.matches("input,select,textarea")) { if (e.key === "Enter" || e.key === "Escape") e.target.blur(); return; }
    if (e.code === "Space") this.interaction.spaceHeld = true;
    const table = e.ctrlKey || e.metaKey ? this.modBindings : e.altKey ? [] : this.bindings;
    const hit = table.find(([match]) => match(e));
    if (hit) { e.preventDefault(); if (!(e.code === "Space" && e.repeat)) hit[1](e); }
  }
}
