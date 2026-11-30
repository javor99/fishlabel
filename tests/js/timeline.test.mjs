import test from "node:test";
import assert from "node:assert/strict";
import { buildLanes } from "../../static/js/annotator/Timeline.js";
import { AnnotationStore } from "../../static/js/domain/AnnotationStore.js";

const R = x => ({ x, y: 0, w: 10, h: 10 });
const colors = { Shark: "#f00", Ray: "#00f", Fish: "#ff0" };

// What: The timeline has one lane per species that has boxes, in catalogue order, with counts, keyframes and spans.
// How: Builds boxes for Shark (two keyframes) and Ray and checks the lane names and order, colour, keyframes, spans, and that Fish has no lane.
test("one lane per species that has boxes, in species-list order, with counts, keyframes and interpolated spans", () => {
  const s = new AnnotationStore([], { fps: 10, frameCount: 200 });
  const a = s.create(0, R(0), "Shark"); s.copyToFrame(a, 20);                    // Shark track: keyframes 0 and 20 -> span 0..20
  s.create(10, R(5), "Ray"); s.create(11, R(5), "Ray");                          // Ray overlaps in time with Shark
  const lanes = buildLanes(s, ["Fish", "Shark", "Ray"], n => colors[n]);
  assert.deepEqual(lanes.map(l => l.name), ["Shark", "Ray"]);                    // "Fish" has no boxes -> no lane; catalogue order kept
  const [shark, ray] = lanes;
  assert.deepEqual([shark.count, shark.color, [...shark.frames]], [2, "#f00", [0, 20]]);
  assert.deepEqual(shark.spans, [[0, 20]]); assert.equal(ray.spans.length, 0);
  assert.deepEqual([...ray.frames].sort((x, y) => x - y), [10, 11]);             // both species are visible at frames 10-11 in separate lanes
});

// What: Species missing from the catalogue still get a lane after the known ones, with tracks counted per lane.
// How: Adds a 'Ghost' box and two Sharks and checks lane order, track counts and the fallback colour.
test("species not in the catalogue (orphans) still get a lane, after the known ones; tracks are counted per lane", () => {
  const s = new AnnotationStore([], { fps: 10, frameCount: 50 });
  s.create(0, R(0), "Ghost"); s.create(1, R(0), "Shark"); s.create(2, R(0), "Shark");
  const lanes = buildLanes(s, ["Shark"], n => colors[n] ?? "#888");
  assert.deepEqual(lanes.map(l => [l.name, l.tracks.size, l.color]), [["Shark", 2, "#f00"], ["Ghost", 1, "#888"]]);
});

// What: No boxes means no lanes.
// How: Builds lanes from an empty store.
test("no boxes -> no lanes", () => {
  assert.deepEqual(buildLanes(new AnnotationStore([], { fps: 10, frameCount: 50 }), ["Shark"], () => "#fff"), []);
});
