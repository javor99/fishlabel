import test from "node:test";
import assert from "node:assert/strict";
import { AnnotationStore } from "../../static/js/domain/AnnotationStore.js";

const mk = (boxes = []) => new AnnotationStore(boxes, { fps: 10, frameCount: 200 });
const R = (x, y = 0, w = 10, h = 10) => ({ x, y, w, h });

// What: Frames between two keyframes of one track get a computed (ghost) box.
// How: Keyframes at frames 0 and 10 give a ghost at frame 5 with x halfway, and nothing after the last keyframe.
test("interpolates between keyframes of the same track", () => {
  const s = mk(); const a = s.create(0, R(0), "Shark");
  s.copyToFrame({ ...a, ...R(100) }, 10);
  const g = s.find(a.track, 5);
  assert.equal(g.ghost, true); assert.equal(g.x, 50);
  assert.equal(s.find(a.track, 11), null);
});

// What: An end marker stops interpolation.
// How: Marks the first box as the end and checks no box is found at frame 2.
test("end-of-track stops interpolation", () => {
  const s = mk(); const a = s.create(0, R(0), "Ray"); s.copyToFrame({ ...a, ...R(10) }, 4);
  s.index.boxesAt(0)[0].end = true; s.touch();                 // SAM marks track ends this way
  assert.equal(s.find(a.track, 2), null);
});

// What: Two keyframes more than 6 s apart are not connected.
// How: Frames 0 and 100 at 10 fps (10 s) give nothing at frame 50.
test("gaps longer than 6 seconds are not bridged", () => {
  const s = mk(); const a = s.create(0, R(0), "Ray"); s.copyToFrame(a, 100);   // 10 s at 10 fps
  assert.equal(s.find(a.track, 50), null);
});

// What: Undo and redo restore earlier states.
// How: Creates, removes, undoes and redoes a box and checks the box count each time.
test("undo / redo restore previous state", () => {
  const s = mk(); const a = s.create(3, R(1), "Ray");
  s.remove(a); assert.equal(s.boxes.length, 0);
  s.undo(); assert.equal(s.boxes.length, 1); s.redo(); assert.equal(s.boxes.length, 0);
});

// What: Dragging a ghost box turns it into a real keyframe as one undo step.
// How: Edits the ghost at frame 5, checks it is now real at x=70, then undo restores the ghost.
test("dragging a ghost materialises it as a keyframe in one undo step", () => {
  const s = mk(); const a = s.create(0, R(0), "Ray"); s.copyToFrame({ ...a, ...R(100) }, 10);
  const ghost = s.find(a.track, 5);
  s.beginEdit(); const b = s.materialize(ghost); b.x = 70; s.touch(true); s.endEdit();
  assert.equal(s.find(a.track, 5).ghost, undefined); assert.equal(s.find(a.track, 5).x, 70);
  s.undo(); assert.equal(s.find(a.track, 5).ghost, true);
});

// What: Baking turns all interpolated boxes into real ones, and copy-from-previous skips ended tracks.
// How: Bakes frames 0-4 (3 new boxes, 5 total). Copy to frame 5 copies 1 box, and after marking the end, copying to frame 6 copies none.
test("bake creates every in-between box; copyFromPrevious skips ended tracks", () => {
  const s = mk(); const a = s.create(0, R(0), "Ray"); s.copyToFrame({ ...a, ...R(40) }, 4);
  const g = s.bakePreview(); assert.equal(g.length, 3); s.bake(g); assert.equal(s.boxes.length, 5);
  assert.equal(s.copyFromPrevious(5), 1);
  s.index.boxesAt(5)[0].end = true; s.touch(); assert.equal(s.copyFromPrevious(6), 0);   // ended track is not carried over
});

// What: Renaming labels works and saved coordinates are rounded to 2 decimals.
// How: Renames A to B and checks the label and that 1.23456 is saved as 1.23.
test("renameLabels and serialize round coordinates", () => {
  const s = mk(); s.create(0, R(1.23456), "A"); s.renameLabels({ A: "B" });
  assert.equal(s.boxes[0].label, "B"); assert.equal(s.serialize()[0].x, 1.23);
});

// What: Changing one box's label changes the whole track (the label belongs to the animal), as one undo step.
// How: Relabels the middle box of a 3-box track to Fish. All three change, the other track does not, and one undo reverts all.
test("relabelling one box relabels the whole track (the label belongs to the animal)", () => {
  const s = mk(); const a = s.create(0, R(0), "Shark"); s.copyToFrame(a, 1); s.copyToFrame(a, 2);
  const other = s.create(0, R(50), "Ray");
  s.setLabel(s.index.boxesAt(1)[0], "Fish");
  assert.deepEqual(s.boxes.filter(b => b.track === a.track).map(b => b.label), ["Fish", "Fish", "Fish"]);
  assert.equal(s.boxes.find(b => b.track === other.track).label, "Ray");
  s.undo(); assert.ok(s.boxes.filter(b => b.track === a.track).every(b => b.label === "Shark"));      // one undo step
});

import { planLabelChanges, describeRemoval, removalDetails } from "../../static/js/annotator/labelPlan.js";

// What: Deleting a species removes its boxes, keeps others, and cannot be undone.
// How: Removes Shark (3 boxes) and checks only Ray remains. Undo must not bring Shark back.
test("deleting species removes its boxes from the video, keeps others, and is not undoable", () => {
  const s = mk(); s.create(0, R(0), "Shark"); const t2 = s.create(1, R(5), "Shark"); s.copyToFrame(t2, 2); s.create(0, R(50), "Ray");
  assert.equal(s.removeByLabels(["Shark"]), 3);
  assert.deepEqual(s.boxes.map(b => b.label), ["Ray"]);
  s.undo(); assert.deepEqual(s.boxes.map(b => b.label), ["Ray"]);            // nothing to undo: Shark boxes cannot come back as orphans
  assert.equal(s.visibleAt(0).length, 1);
});

// What: The label edit plan lists what will be removed or renamed and ignores new or unchanged species.
// How: Compares an original list with edited items and checks the removed/renamed result, then an unchanged list gives nothing.
test("planLabelChanges separates deletions from renames and ignores new/untouched species", () => {
  const original = [{ name: "Shark" }, { name: "Ray" }, { name: "Fish" }];
  const items = [{ name: "Ray", orig: "Ray" }, { name: "Spiny lobster", orig: "Fish" }, { name: "Crab" /* new */ }];
  assert.deepEqual(planLabelChanges(original, items), { removed: ["Shark"], renamed: [{ from: "Fish", to: "Spiny lobster" }] });
  assert.deepEqual(planLabelChanges(original, original.map(l => ({ ...l, orig: l.name }))), { removed: [], renamed: [] });
});

// What: The delete confirmation names what will be lost in seconds and is skipped when nothing is lost.
// How: Checks the message text (rounded seconds, number of videos, 'cannot be undone', no mention of boxes). No usage means null, and without server data it uses this video's own time.
test("the confirmation spells out exactly what will be deleted, and is skipped when nothing is lost", () => {
  const msg = describeRemoval(["Shark", "Ray"], { Shark: { seconds: 14.6, videos: 2 }, Ray: { seconds: 0.4, videos: 1 } }, {});
  assert.match(msg, /remove 15 s of labelled footage/); assert.match(msg, /“Shark” \(15 s on screen, in 2 videos\)/); assert.match(msg, /“Ray” \(0\.4 s on screen\)/); assert.match(msg, /cannot be undone/);
  assert.doesNotMatch(msg, /box/);                                                           // time, never box/frame counts
  assert.equal(describeRemoval(["Unused"], {}, {}), null);                                  // nothing to lose -> no scary dialog
  assert.match(describeRemoval(["Shark"], {}, { Shark: 5 }), /remove 5\.0 s of labelled footage/);   // falls back to this video's own screen time offline
});

// ---- read-only (someone else holds the edit lock): nothing may change, in one place
import { AnnotationStore as _Store } from "../../static/js/domain/AnnotationStore.js";
// What: A read-only store ignores every edit, and editing works again once it is unlocked.
// How: Turns on readOnly and tries create, remove, relabel, undo, redo and begin-edit. Checks nothing changed and the version is the same. Then turns it off and relabels.
test("a read-only store refuses every kind of edit", () => {
  const s = new _Store([{ id: 1, frame: 0, track: 1, label: "Fish", x: 1, y: 1, w: 10, h: 10 }], { fps: 25, frameCount: 100 });
  s.readOnly = true; const v = s.version;
  s.create(5, { x: 1, y: 1, w: 5, h: 5 }, "Fish"); s.removeTrack(1); s.setLabel(s.boxes[0], "Shark"); s.undo(); s.redo(); s.beginEdit();
  assert.equal(s.beginAuto(), null);
  assert.equal(s.boxes.length, 1); assert.equal(s.boxes[0].label, "Fish"); assert.equal(s.version, v);
  s.readOnly = false; s.setLabel(s.boxes[0], "Shark");
  assert.equal(s.boxes[0].label, "Shark");                              // editing works again when the lock is ours
});


// What: "Cut track here" deletes the rest of that track and nothing else.
// How: Track A has keyframes at frames 0, 10 and 20, track B has one at 15. Cutting A at frame 10 leaves A at 0 and 10, keeps B, and one undo restores everything.
test("cutAfter removes only this track's later boxes, in one undo step", () => {
  const s = mk(); const a = s.create(0, R(0), "Ray"); s.copyToFrame({ ...a, ...R(10) }, 10); s.copyToFrame({ ...a, ...R(20) }, 20);
  const b = s.create(15, R(5), "Shark");
  assert.equal(s.cutAfter(s.index.boxesAt(10).find(x => x.track === a.track)), 1);
  assert.deepEqual(s.boxes.filter(x => x.track === a.track).map(x => x.frame).sort((p, q) => p - q), [0, 10]);
  assert.equal(s.boxes.filter(x => x.track === b.track).length, 1);
  s.undo(); assert.equal(s.boxes.filter(x => x.track === a.track).length, 3);
});

// What: Cutting on an interpolated frame keeps that frame.
// How: Keyframes at 0 and 10; the box at frame 4 is interpolated. Cutting there makes frame 4 real and removes frame 10, so the track now ends at frame 4.
test("cutAfter on an interpolated frame makes it real first", () => {
  const s = mk(); const a = s.create(0, R(0), "Ray"); s.copyToFrame({ ...a, ...R(10) }, 10);
  const ghost = s.find(a.track, 4); assert.ok(ghost.ghost);
  assert.equal(s.cutAfter(ghost), 1);
  assert.deepEqual(s.boxes.map(x => x.frame).sort((p, q) => p - q), [0, 4]);
  assert.ok(s.find(a.track, 4) && !s.find(a.track, 4).ghost && s.find(a.track, 5) === null);
});

// What: Cutting at the end of a track, or in read-only mode, changes nothing.
// How: Cuts at the last keyframe (returns 0, no new undo step); then switches to read-only and cuts an earlier box (returns 0, boxes unchanged).
test("cutAfter does nothing at the end of a track or when read-only", () => {
  const s = mk(); const a = s.create(0, R(0), "Ray"); s.copyToFrame({ ...a, ...R(10) }, 10);
  const v = s.version; assert.equal(s.cutAfter(s.index.boxesAt(10)[0]), 0); assert.equal(s.version, v);
  s.readOnly = true; assert.equal(s.cutAfter(s.index.boxesAt(0)[0]), 0); assert.equal(s.boxes.length, 2);
});


// What: The delete dialog gets structured data: total seconds plus one line per species that actually loses footage.
// How: Shark has 14.6 s in 2 videos, Ray 0.4 s, Unused nothing. Only Shark and Ray are listed, totalling 15 s; with nothing to lose it returns null.
test("removalDetails lists only species that lose footage, with their seconds", () => {
  const d = removalDetails(["Shark", "Ray", "Unused"], { Shark: { seconds: 14.6, videos: 2 }, Ray: { seconds: 0.4, videos: 1 } }, {});
  assert.deepEqual(d.items.map(i => [i.name, i.seconds, i.videos]), [["Shark", 14.6, 2], ["Ray", 0.4, 1]]);
  assert.ok(Math.abs(d.total - 15) < 1e-9);
  assert.equal(removalDetails(["Unused"], {}, {}), null);
});

// What: Accepting a find-similar match labels its whole stretch as ONE track, in ONE undo step.
// How: Three sightings (frames 10, 30, 50) become one track whose boxes between are interpolated, it ends at the last sighting, and undo removes it all.
test("createTrack adds a whole match as one track and one undo step", () => {
  const s = new AnnotationStore([], { fps: 10, frameCount: 100 });
  const t = s.createTrack([{ frame: 30, x: 5, y: 5, w: 10, h: 10 }, { frame: 10, x: 1, y: 1, w: 10, h: 10 }, { frame: 50, x: 9, y: 9, w: 10, h: 10 }], "Wrasse");
  assert.equal(new Set(s.boxes.map(b => b.track)).size, 1); assert.equal(s.boxes.length, 3);
  assert.ok(s.visibleAt(20).some(b => b.track === t && b.ghost));            // between sightings: interpolated
  assert.equal(s.visibleAt(60).filter(b => b.track === t).length, 0);        // ends at the last sighting
  s.undo(); assert.equal(s.boxes.length, 0);
  s.readOnly = true; assert.equal(s.createTrack([{ frame: 1, x: 0, y: 0, w: 5, h: 5 }], "x"), null);
});
