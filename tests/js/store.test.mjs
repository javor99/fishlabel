import test from "node:test";
import assert from "node:assert/strict";
import { AnnotationStore } from "../../static/js/domain/AnnotationStore.js";

const mk = (boxes = []) => new AnnotationStore(boxes, { fps: 10, frameCount: 200 });
const R = (x, y = 0, w = 10, h = 10) => ({ x, y, w, h });

test("interpolates between keyframes of the same track", () => {
  const s = mk(); const a = s.create(0, R(0), "Shark");
  s.copyToFrame({ ...a, ...R(100) }, 10);
  const g = s.find(a.track, 5);
  assert.equal(g.ghost, true); assert.equal(g.x, 50);
  assert.equal(s.find(a.track, 11), null);
});

test("end-of-track stops interpolation", () => {
  const s = mk(); const a = s.create(0, R(0), "Ray"); s.copyToFrame({ ...a, ...R(10) }, 4);
  s.toggleEnd(s.index.boxesAt(0)[0]);
  assert.equal(s.find(a.track, 2), null);
});

test("gaps longer than 6 seconds are not bridged", () => {
  const s = mk(); const a = s.create(0, R(0), "Ray"); s.copyToFrame(a, 100);   // 10 s at 10 fps
  assert.equal(s.find(a.track, 50), null);
});

test("undo / redo restore previous state", () => {
  const s = mk(); const a = s.create(3, R(1), "Ray");
  s.remove(a); assert.equal(s.boxes.length, 0);
  s.undo(); assert.equal(s.boxes.length, 1); s.redo(); assert.equal(s.boxes.length, 0);
});

test("dragging a ghost materialises it as a keyframe in one undo step", () => {
  const s = mk(); const a = s.create(0, R(0), "Ray"); s.copyToFrame({ ...a, ...R(100) }, 10);
  const ghost = s.find(a.track, 5);
  s.beginEdit(); const b = s.materialize(ghost); b.x = 70; s.touch(true); s.endEdit();
  assert.equal(s.find(a.track, 5).ghost, undefined); assert.equal(s.find(a.track, 5).x, 70);
  s.undo(); assert.equal(s.find(a.track, 5).ghost, true);
});

test("bake creates every in-between box; copyFromPrevious skips ended tracks", () => {
  const s = mk(); const a = s.create(0, R(0), "Ray"); s.copyToFrame({ ...a, ...R(40) }, 4);
  const g = s.bakePreview(); assert.equal(g.length, 3); s.bake(g); assert.equal(s.boxes.length, 5);
  assert.equal(s.copyFromPrevious(5), 1);
  s.toggleEnd(s.index.boxesAt(5)[0]); assert.equal(s.copyFromPrevious(6), 0);   // ended track is not carried over
});

test("renameLabels and serialize round coordinates", () => {
  const s = mk(); s.create(0, R(1.23456), "A"); s.renameLabels({ A: "B" });
  assert.equal(s.boxes[0].label, "B"); assert.equal(s.serialize()[0].x, 1.23);
});

test("relabelling one box relabels the whole track (the label belongs to the animal)", () => {
  const s = mk(); const a = s.create(0, R(0), "Shark"); s.copyToFrame(a, 1); s.copyToFrame(a, 2);
  const other = s.create(0, R(50), "Ray");
  s.setLabel(s.index.boxesAt(1)[0], "Fish");
  assert.deepEqual(s.boxes.filter(b => b.track === a.track).map(b => b.label), ["Fish", "Fish", "Fish"]);
  assert.equal(s.boxes.find(b => b.track === other.track).label, "Ray");
  s.undo(); assert.ok(s.boxes.filter(b => b.track === a.track).every(b => b.label === "Shark"));      // one undo step
});

import { planLabelChanges, describeRemoval } from "../../static/js/annotator/labelPlan.js";

test("deleting species removes its boxes from the video, keeps others, and is not undoable", () => {
  const s = mk(); s.create(0, R(0), "Shark"); const t2 = s.create(1, R(5), "Shark"); s.copyToFrame(t2, 2); s.create(0, R(50), "Ray");
  assert.equal(s.removeByLabels(["Shark"]), 3);
  assert.deepEqual(s.boxes.map(b => b.label), ["Ray"]);
  s.undo(); assert.deepEqual(s.boxes.map(b => b.label), ["Ray"]);            // nothing to undo: Shark boxes cannot come back as orphans
  assert.equal(s.visibleAt(0).length, 1);
});

test("planLabelChanges separates deletions from renames and ignores new/untouched species", () => {
  const original = [{ name: "Shark" }, { name: "Ray" }, { name: "Fish" }];
  const items = [{ name: "Ray", orig: "Ray" }, { name: "Spiny lobster", orig: "Fish" }, { name: "Crab" /* new */ }];
  assert.deepEqual(planLabelChanges(original, items), { removed: ["Shark"], renamed: [{ from: "Fish", to: "Spiny lobster" }] });
  assert.deepEqual(planLabelChanges(original, original.map(l => ({ ...l, orig: l.name }))), { removed: [], renamed: [] });
});

test("the confirmation spells out exactly what will be deleted, and is skipped when nothing is lost", () => {
  const msg = describeRemoval(["Shark", "Ray"], { Shark: { seconds: 14.6, videos: 2 }, Ray: { seconds: 0.4, videos: 1 } }, {});
  assert.match(msg, /remove 15 s of labelled footage/); assert.match(msg, /“Shark” \(15 s on screen, in 2 videos\)/); assert.match(msg, /“Ray” \(0\.4 s on screen\)/); assert.match(msg, /cannot be undone/);
  assert.doesNotMatch(msg, /box/);                                                           // time, never box/frame counts
  assert.equal(describeRemoval(["Unused"], {}, {}), null);                                  // nothing to lose -> no scary dialog
  assert.match(describeRemoval(["Shark"], {}, { Shark: 5 }), /remove 5\.0 s of labelled footage/);   // falls back to this video's own screen time offline
});

// ---- read-only (someone else holds the edit lock): nothing may change, in one place
import { AnnotationStore as _Store } from "../../static/js/domain/AnnotationStore.js";
test("a read-only store refuses every kind of edit", () => {
  const s = new _Store([{ id: 1, frame: 0, track: 1, label: "Fish", x: 1, y: 1, w: 10, h: 10 }], { fps: 25, frameCount: 100 });
  s.readOnly = true; const v = s.version;
  s.create(5, { x: 1, y: 1, w: 5, h: 5 }, "Fish"); s.removeTrack(1); s.setLabel(s.boxes[0], "Shark"); s.undo(); s.redo(); s.beginEdit();
  assert.equal(s.beginAuto(), null);
  assert.equal(s.boxes.length, 1); assert.equal(s.boxes[0].label, "Fish"); assert.equal(s.version, v);
  s.readOnly = false; s.setLabel(s.boxes[0], "Shark");
  assert.equal(s.boxes[0].label, "Shark");                              // editing works again when the lock is ours
});
