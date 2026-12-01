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

// What: The track starts and ends in the same place whether species lanes are on or off, and the tooltip frame mapping agrees.
// How: Builds a Timeline on a stub canvas 1000 px wide, reads the label-column width and the frame under the track's first pixel, last pixel and middle, with lanes off and then on. Both readings must be identical, the first pixel is frame 0 and the last is the final frame.
import { Timeline, GUTTER } from "../../static/js/annotator/Timeline.js";
test("the track's start and end never move when lanes are toggled", () => {
  const cv = { getContext: () => ({}), addEventListener() {}, style: {}, clientWidth: 1000, getBoundingClientRect: () => ({ left: 0, top: 0, width: 1000 }), setPointerCapture() {} };
  const store = new AnnotationStore([], { fps: 10, frameCount: 100 });
  const tl = new Timeline(cv, { store, player: { frameCount: 100, fps: 10, pause() {}, seek() {} }, tip: null, labels: null });
  const probe = () => [tl.gutter, tl.frameAt(GUTTER), tl.frameAt(1000), tl.frameAt(GUTTER + (1000 - GUTTER) / 2)];
  tl.setExpanded(false); const collapsed = probe();
  tl.setExpanded(true); const expanded = probe();
  assert.deepEqual(collapsed, expanded);
  assert.equal(expanded[0], GUTTER); assert.equal(expanded[1], 0); assert.equal(expanded[2], 99); assert.equal(expanded[3], 50);
});
