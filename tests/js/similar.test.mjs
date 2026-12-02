import test from "node:test";
import assert from "node:assert/strict";
import { SimilarSearch } from "../../static/js/annotator/SimilarSearch.js";
import { SamAssist } from "../../static/js/annotator/SamAssist.js";
import { AnnotationStore } from "../../static/js/domain/AnnotationStore.js";
import { Selection } from "../../static/js/domain/Selection.js";
import { LabelCatalog } from "../../static/js/domain/LabelCatalog.js";

const payload = (state, extra = {}) => ({ scan: { id: "s1", state, label: "Lobster", progress: { done_s: 0, total_s: 60, pct: 0 }, ...extra.scan },
  thresholds: { floor: .4, default: .7 }, threshold: .7, scenes: extra.scenes ?? [], screen_time_s: 0, video_duration_s: 60 });
const sleep = ms => new Promise(r => setTimeout(r, ms));

// What: A started search is polled until done, and scenes arrive in seconds.
// How: A fake API returns preparing, running and done. Checks the request sent, running flag, state sequence, and that the scene duration is 11 s (seconds, not frames).
test("a started search is followed until it is done, and scenes arrive in seconds", async () => {
  const seq = [payload("preparing"), payload("running", { scan: { progress: { done_s: 30, total_s: 60, pct: 50 } } }),
    payload("done", { scenes: [{ start: 48.5, end: 59.5, duration: 11, score: .85, frame: 1500, verdict: null, best: { box: [1, 2, 3, 4], thumb: "AA" } }] })];
  let i = 0, started;
  const api = { similarList: async () => [], similarStart: async (v, b) => (started = b, { id: "s1" }), similarResults: async () => seq[Math.min(i++, 2)] };
  const s = new SimilarSearch({ api, videoId: "v", fps: 30, pollMs: 5 }); const states = []; s.on("change", () => s.scan && states.push(s.scan.scan.state));
  await s.start(6, 2);
  assert.deepEqual(started, { track: 6, interval_s: 2 }); assert.equal(s.running, true);
  await sleep(80);
  assert.equal(s.running, false); assert.deepEqual([...new Set(states)], ["preparing", "running", "done"]);
  assert.equal(s.scan.scenes[0].duration, 11);                                         // a duration in seconds, not a frame count
  s.dispose();
});

// What: The sensitivity slider reloads scenes, and a slow older answer cannot replace a newer one.
// How: Sends threshold 0.5 (delayed) and then 0.6, so the older response arrives last. The final state must use 0.6.
test("moving the sensitivity slider reloads scenes, and a slow older answer never overwrites a newer one", async () => {
  const calls = [];
  const api = { similarList: async () => [], similarStart: async () => ({ id: "s1" }),
    similarResults: async (id, th) => { calls.push(th); if (th === .5) await sleep(40); return { ...payload("done"), threshold: th ?? .7 }; } };
  const s = new SimilarSearch({ api, videoId: "v", fps: 30, pollMs: 5 }); await s.start(1, 2);
  const slow = s.setThreshold(.5), fast = s.setThreshold(.6);                        // the older request resolves last
  await Promise.all([slow, fast]);
  assert.equal(s.scan.threshold, .6); assert.deepEqual(calls.slice(-2), [.5, .6]);
});

// What: Accept/reject verdicts toggle, are sent to the server, and cancelling clears the results.
// How: Accepts twice (second one undoes it), then rejects. Checks the calls sent, then cancel deletes the scan and clears the state.
test("verdicts toggle, are sent to the server, and cancel clears the results", async () => {
  const sent = []; let deleted = null;
  const scene = { start: 10, end: 12, verdict: null };
  const api = { similarList: async () => [], similarStart: async () => ({ id: "s1" }), similarResults: async () => payload("done", { scenes: [scene] }),
    similarFeedback: async (id, start, v) => sent.push([id, start, v]), similarDelete: async id => { deleted = id; } };
  const s = new SimilarSearch({ api, videoId: "v", fps: 30 }); await s.start(1, 2);
  await s.verdict(s.scan.scenes[0], "accept"); assert.equal(s.scan.scenes[0].verdict, "accept");
  await s.verdict(s.scan.scenes[0], "accept"); assert.equal(s.scan.scenes[0].verdict, null);          // clicking again undoes it
  await s.verdict(s.scan.scenes[0], "reject");
  assert.deepEqual(sent, [["s1", 10, "accept"], ["s1", 10, null], ["s1", 10, "reject"]]);
  await s.cancel(); assert.equal(deleted, "s1"); assert.equal(s.scan, null);
});

// What: Opening a video restores its latest search, and a failed start shows the reason.
// How: A list of two old scans restores the first. A start that throws leaves no scan, sets the error text and is not busy.
test("opening a video restores its latest search; a failing start shows the reason instead of hanging", async () => {
  const restored = new SimilarSearch({ api: { similarList: async () => [{ id: "old" }, { id: "older" }], similarResults: async id => ({ ...payload("done"), scan: { ...payload("done").scan, id } }) }, videoId: "v", fps: 30 });
  await restored.init(); assert.equal(restored.scan.scan.id, "old");
  const failing = new SimilarSearch({ api: { similarStart: async () => { throw new Error("Similarity search needs the SAM worker"); } }, videoId: "v", fps: 30 });
  await failing.start(1, 2); assert.equal(failing.scan, null); assert.match(failing.error, /needs the SAM worker/); assert.equal(failing.busy, false);
});

// What: Tracking a found scene uses the reference's own label and name, with no AI call and no new species.
// How: Passes a prompt and label with the request. Checks the prompt sent, nothing saved, and that all boxes have the label 'Lobster'.
test("tracking a scene uses the reference's own label and name (no AI call, no new species)", async () => {
  const store = new AnnotationStore([], { fps: 10, frameCount: 100 }), cat = new LabelCatalog([{ name: "Fish (unidentified)", color: "#1" }, { name: "Lobster", color: "#2" }]);
  const asked = []; let saved = 0;
  const api = { assistStatus: async () => ({ available: true, max_seconds: 10 }), assistPrepare: async () => ({ state: "ready", pct: 1 }), assistPrepareStatus: async () => ({ state: "ready", pct: 1 }),
    assistTrack: async function* (v, body) { asked.push(body); yield { prompt: body.prompt, prompts: [body.prompt], described: false }; yield { frame: 7, x: 1, y: 1, w: 5, h: 5 }; yield { frame: 8, x: 1, y: 1, w: 5, h: 5 }; },
    saveLabels: async l => { saved++; return l; } };
  const a = new SamAssist({ api, store, selection: new Selection(), labels: cat, videoId: "v", fps: 10 }); await a.init();
  await a.requestAt(7, { x: 3, y: 3 }, { prompt: "lobster", label: "Lobster" });
  assert.equal(asked[0].prompt, "lobster"); assert.equal(saved, 0);
  assert.deepEqual([...new Set(store.boxes.map(b => b.label))], ["Lobster"]);
});

import { matchStrength, suggestionAt, nearestMoment } from "../../static/js/annotator/similarHelpers.js";

const presets = { strict: { threshold: .8 }, balanced: { threshold: .7 }, loose: { threshold: .6 } };
const scene = (extra = {}) => ({ start: 48.5, end: 59.5, verdict: null, frame: 1470, best: { t: 49, box: [1, 2, 3, 4] },
  moments: [{ t: 49, box: [10, 10, 100, 50], score: .85 }, { t: 51, box: [20, 10, 100, 50], score: .9 }, { t: 55, box: [30, 12, 100, 50], score: .7 }], ...extra });

// What: The match score is shown in words relative to the strictness presets.
// How: Checks 0.85 is Strong, 0.75 Likely and 0.62 Weak, and without presets it shows a percent.
test("match strength is explained in words relative to the strictness presets", () => {
  assert.deepEqual([matchStrength(.85, presets).text, matchStrength(.75, presets).text, matchStrength(.62, presets).text], ["Strong match", "Likely match", "Weak guess"]);
  assert.equal(matchStrength(.5, null).text, "50% match");
});

// What: A suggested box shows only near a matching moment, and the nearest moment wins.
// How: Checks times near a sample use its box, between samples the closer one, 2 s from both gives null, no moments gives null, and nearestMoment picks the right sample.
test("the suggested box shows at the matching moments only (no stale box far from a sample), nearest moment wins", () => {
  const sc = scene();
  assert.deepEqual(suggestionAt(sc, 49.2, 2).box, [10, 10, 100, 50]);
  assert.deepEqual(suggestionAt(sc, 50.4, 2).box, [20, 10, 100, 50]);                 // between samples: the closer one
  assert.equal(suggestionAt(sc, 53, 2), null);                                         // 2 s from both: nothing guessed
  assert.equal(suggestionAt({ moments: [] }, 5, 2), null); assert.equal(nearestMoment(sc, 54).t, 55);
});

// What: Selecting a scene shows its box on the video, and advance() moves to the next undecided scene, wrapping around.
// How: Runs three scenes with one decided. Checks the suggestion, skipping the decided one, wrap-around, null when all are decided, the balanced preset, and that mark() sets a verdict rather than toggling.
test("selecting a scene exposes its box for the video overlay; advance() moves to the next undecided scene and wraps", async () => {
  const scenes = [scene({ start: 10, moments: [{ t: 10, box: [1, 1, 5, 5], score: .9 }] }), scene({ start: 30, verdict: "accept" }), scene({ start: 50 })];
  const api = { similarList: async () => [], similarStart: async () => ({ id: "s1" }), similarFeedback: async () => ({}),
    similarResults: async () => ({ scan: { id: "s1", state: "done", label: "Lobster", interval_s: 2, progress: {} }, thresholds: {}, threshold: .7, presets, scenes }) };
  const s = new SimilarSearch({ api, videoId: "v", fps: 30 }); await s.start(1, 2);
  assert.equal(s.suggestion(10), null);                                                // nothing selected -> nothing drawn
  s.select(scenes[0]); assert.deepEqual(s.suggestion(10.3), { box: [1, 1, 5, 5], score: .9, t: 10, label: "Lobster" });
  assert.equal(s.advance().start, 50);                                                 // skips the already-decided scene at 30
  await s.mark(scenes[2], "reject"); assert.equal(s.advance().start, 10);              // wraps to the remaining undecided one
  await s.mark(scenes[0], "accept"); assert.equal(s.advance(), null); assert.equal(s.selected, null);   // all decided
  assert.equal(s.preset, "balanced");                                                  // threshold .7 equals the balanced preset
  await s.mark(scenes[0], "accept"); assert.equal(scenes[0].verdict, "accept");        // mark() sets, it never toggles off
});

// What: Picking a possible match jumps to its FIRST sighting, not the best-scoring moment (which can be near the end).
// How: A scene with sightings at 4 s, 6 s (best) and 8 s at 10 fps jumps to frame 40; a scene without moments falls back to its start.
test("a possible match jumps to where the animal first appears", async () => {
  const { sceneJumpFrame } = await import("../../static/js/annotator/similarHelpers.js");
  assert.equal(sceneJumpFrame({ start: 3.5, moments: [{ t: 6 }, { t: 4 }, { t: 8 }] }, 10), 40);
  assert.equal(sceneJumpFrame({ start: 3.5 }, 10), 35);
});
