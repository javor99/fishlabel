import test from "node:test";
import assert from "node:assert/strict";
import { fmtSpan, fmtClock } from "../../static/js/ui/format.js";
import { AnnotationStore } from "../../static/js/domain/AnnotationStore.js";
import { buildLanes } from "../../static/js/annotator/Timeline.js";

// What: Time values are shown the way people read them (seconds, minutes, hours).
// How: Runs a table of numbers through fmtSpan (rounding and unit boundaries, null shows a dash) and a few through fmtClock.
test("screen time reads like people say it", () => {
  const cases = [[0, "0 s"], [0.04, "0 s"], [0.4, "0.4 s"], [8.44, "8.4 s"], [9.96, "10.0 s"], [10, "10 s"], [42.2, "42 s"], [59.6, "1 min"], [72, "1 min 12 s"],
    [3599, "59 min 59 s"], [3599.6, "1 h 00 min"], [3720, "1 h 02 min"], [3570, "59 min 30 s"], [7199.7, "2 h 00 min"], [86400, "24 h 00 min"], [null, "–"]];
  for (const [s, want] of cases) assert.equal(fmtSpan(s), want, `fmtSpan(${s})`);
  assert.equal(fmtClock(48.4), "0:48"); assert.equal(fmtClock(725), "12:05"); assert.equal(fmtClock(3723), "1:02:03");
});

// What: Screen time counts distinct moments, so two animals in one frame count once.
// How: Creates three Shark frames, a second shark in one of them and one Ray. Checks per-species, total and auto times at 10 fps and the timeline lane seconds.
test("species screen time counts distinct moments, not boxes: two animals in one frame are one moment", () => {
  const s = new AnnotationStore([], { fps: 10, frameCount: 500 });
  const a = s.create(0, { x: 0, y: 0, w: 10, h: 10 }, "Shark"); s.copyToFrame(a, 1); s.copyToFrame(a, 2);          // 3 moments
  s.create(1, { x: 50, y: 0, w: 10, h: 10 }, "Shark");                                                              // a 2nd shark in frame 1: same moment
  s.create(20, { x: 0, y: 0, w: 10, h: 10 }, "Ray");
  assert.equal(s.boxes.length, 5);
  assert.deepEqual(s.screenTimeByLabel(10), { Shark: 0.3, Ray: 0.1 });
  assert.equal(s.screenTime(10), 0.4); assert.equal(s.screenTime(10, "Shark"), 0.3); assert.equal(s.autoScreenTime(10), 0);
  const lanes = buildLanes(s, ["Shark", "Ray"], () => "#fff", 10);
  assert.deepEqual(lanes.map(l => [l.name, l.seconds]), [["Shark", 0.3], ["Ray", 0.1]]);
});
