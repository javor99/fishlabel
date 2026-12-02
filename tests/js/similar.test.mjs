import test from "node:test";
import assert from "node:assert/strict";
import { SimilarSearch } from "../../static/js/annotator/SimilarSearch.js";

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

// What: Opening a video restores its latest search, and a failed start shows the reason.
// How: A list of two old scans restores the first. A start that throws leaves no scan, sets the error text and is not busy.
test("opening a video restores its latest search; a failing start shows the reason instead of hanging", async () => {
  const restored = new SimilarSearch({ api: { similarList: async () => [{ id: "old" }, { id: "older" }], similarResults: async id => ({ ...payload("done"), scan: { ...payload("done").scan, id } }) }, videoId: "v", fps: 30 });
  await restored.init(); assert.equal(restored.scan.scan.id, "old");
  const failing = new SimilarSearch({ api: { similarStart: async () => { throw new Error("Similarity search needs the SAM worker"); } }, videoId: "v", fps: 30 });
  await failing.start(1, 2); assert.equal(failing.scan, null); assert.match(failing.error, /needs the SAM worker/); assert.equal(failing.busy, false);
});

import { matchStrength } from "../../static/js/annotator/similarHelpers.js";

const presets = { strict: { threshold: .8 }, balanced: { threshold: .7 }, loose: { threshold: .6 } };
const scene = (extra = {}) => ({ start: 48.5, end: 59.5, verdict: null, frame: 1470, best: { t: 49, box: [1, 2, 3, 4] },
  moments: [{ t: 49, box: [10, 10, 100, 50], score: .85 }, { t: 51, box: [20, 10, 100, 50], score: .9 }, { t: 55, box: [30, 12, 100, 50], score: .7 }], ...extra });

// What: The match score is shown in words relative to the strictness presets.
// How: Checks 0.85 is Strong, 0.75 Likely and 0.62 Weak, and without presets it shows a percent.
test("match strength is explained in words relative to the strictness presets", () => {
  assert.deepEqual([matchStrength(.85, presets).text, matchStrength(.75, presets).text, matchStrength(.62, presets).text], ["Strong match", "Likely match", "Weak guess"]);
  assert.equal(matchStrength(.5, null).text, "50% match");
});
