import test from "node:test";
import assert from "node:assert/strict";
import { readNdjson } from "../../static/js/annotator/NdjsonReader.js";
import { SamAssist } from "../../static/js/annotator/SamAssist.js";
import { AnnotationStore } from "../../static/js/domain/AnnotationStore.js";
import { Selection } from "../../static/js/domain/Selection.js";
import { LabelCatalog } from "../../static/js/domain/LabelCatalog.js";

const streamOf = chunks => new Response(new ReadableStream({ start(c) { chunks.forEach(x => c.enqueue(new TextEncoder().encode(x))); c.close(); } }));

test("ndjson reader reassembles lines split across chunks", async () => {
  const out = []; for await (const o of readNdjson(streamOf(['{"a":1}\n{"b"', ':2}\n', '{"c":3}']))) out.push(o);
  assert.deepEqual(out, [{ a: 1 }, { b: 2 }, { c: 3 }]);
});

function setup(gen) {
  const store = new AnnotationStore([], { fps: 10, frameCount: 100 }), selection = new Selection(), labels = new LabelCatalog([{ name: "Shark", color: "#f00" }]);
  const api = { assistStatus: async () => ({ available: true, max_seconds: 10 }), assistTrack: gen,
    assistPrepare: async () => ({ state: "ready", pct: 1, detail: "" }), assistPrepareStatus: async () => ({ state: "ready", pct: 1, detail: "" }) };
  return { store, selection, a: new SamAssist({ api, store, selection, labels, videoId: "v", fps: 10 }) };
}

test("click creates one auto track, selects it, and undo removes all of it in one step", async () => {
  const { store, selection, a } = setup(async function* () { for (let i = 0; i < 5; i++) yield { frame: 3 + i, x: i, y: 1, w: 10, h: 10, end: i === 4 }; });
  await a.init(); const phases = []; a.on("state", s => phases.push(s.phase));
  await a.requestAt(3, { x: 5, y: 5 });
  assert.equal(store.boxes.length, 5); assert.ok(store.boxes.every(b => b.auto && b.track === selection.track && b.label === "Shark"));
  assert.equal(store.boxes[4].end, true); assert.deepEqual([...new Set(phases)], ["waiting", "tracking", "idle"]);
  store.undo(); assert.equal(store.boxes.length, 0);
});

test("errors are reported, nothing is added; cancel keeps partial track", async () => {
  let s = setup(async function* () { throw new Error("No object found at that point"); });
  await s.a.init(); let last; s.a.on("state", x => last = x); await s.a.requestAt(0, { x: 1, y: 1 });
  assert.equal(last.phase, "error"); assert.equal(s.store.boxes.length, 0);
  s = setup(async function* (id, c, signal) { yield { frame: 0, x: 0, y: 0, w: 5, h: 5 }; yield { frame: 1, x: 0, y: 0, w: 5, h: 5 }; s.a.cancel(); if (signal.aborted) throw Object.assign(new Error("x"), { name: "AbortError" }); });
  await s.a.init(); await s.a.requestAt(0, { x: 1, y: 1 }); assert.equal(s.store.boxes.length, 2);
});

test("disabled or busy assist ignores clicks", async () => {
  const s = setup(async function* () { yield { frame: 0, x: 0, y: 0, w: 5, h: 5 }; });
  assert.equal(await s.a.requestAt(0, { x: 1, y: 1 }), false);   // before init => not enabled
});

test("prompt info line is shown, not stored as a box", async () => {
  const { store, a } = setup(async function* () { yield { prompt: "octopus", described: true }; yield { frame: 2, x: 1, y: 1, w: 5, h: 5 }; yield { frame: 3, x: 1, y: 1, w: 5, h: 5 }; });
  await a.init(); const seen = []; a.on("state", s => seen.push(s));
  await a.requestAt(2, { x: 3, y: 3 });
  assert.equal(store.boxes.length, 2); assert.equal(a.lastPrompt, "octopus");
  assert.ok(seen.some(s => s.phase === "tracking" && s.prompt === "octopus" && s.described));
  assert.match(seen.at(-1).message, /octopus/);
});

test("stage events drive the status (no more frozen 'asking AI'); pings are ignored", async () => {
  const { store, a } = setup(async function* () {
    yield { stage: "starting" }; yield { stage: "describing" }; yield { prompt: "coral", prompts: ["coral"], described: true };
    yield { stage: "uploading", pct: 0.4 }; yield { ping: 1 }; yield { stage: "finding" }; yield { frame: 1, x: 1, y: 1, w: 5, h: 5 };
  });
  await a.init(); const seen = []; a.on("state", s => seen.push(s));
  await a.requestAt(1, { x: 3, y: 3 });
  assert.deepEqual(seen.filter(s => s.stage).map(s => s.stage), ["starting", "describing", "uploading", "finding"]);
  assert.equal(seen.find(s => s.stage === "uploading").pct, 0.4); assert.equal(store.boxes.length, 1);
});

test("a dropped connection is explained in plain words", async () => {
  const { a } = setup(async function* () { throw new TypeError("NetworkError when attempting to fetch resource."); });
  await a.init(); let last; a.on("state", s => last = s); await a.requestAt(0, { x: 1, y: 1 });
  assert.equal(last.phase, "error"); assert.match(last.message, /Lost the connection to FishLabel/); assert.doesNotMatch(last.message, /NetworkError/);
});

test("opening a video prepares it in the background and reports progress until ready", async () => {
  const store = new AnnotationStore([], { fps: 10, frameCount: 100 });
  const states = [{ state: "preparing", pct: 0.2, detail: "sending" }, { state: "preparing", pct: 0.7, detail: "sending" }, { state: "ready", pct: 1, detail: "" }];
  let polls = 0, started = 0;
  const api = { assistStatus: async () => ({ available: true }), assistPrepare: async () => (started++, { state: "preparing", pct: 0, detail: "making a light copy" }),
    assistPrepareStatus: async () => states[polls++], assistTrack: async function* () {} };
  const a = new SamAssist({ api, store, selection: new Selection(), labels: new LabelCatalog([{ name: "x", color: "#fff" }]), videoId: "v", fps: 10 });
  const seen = []; a.on("prep", s => seen.push(s.state + ":" + s.pct));
  await a.init(); await new Promise(r => setTimeout(r, 2400));
  assert.equal(started, 1); assert.deepEqual(seen, ["preparing:0", "preparing:0.2", "preparing:0.7", "ready:1"]);
});

test("LabelCatalog.match is exact (plural/case/parenthesis tolerant) and never collapses specific names into generic ones", () => {
  const c = new LabelCatalog([{ name: "Fish (unidentified)", color: "#1" }, { name: "Shark", color: "#2" }, { name: "Rays", color: "#3" }]);
  assert.equal(c.match(["shark"]), "Shark"); assert.equal(c.match(["fish"]), "Fish (unidentified)"); assert.equal(c.match(["ray"]), "Rays");
  assert.equal(c.match(["orange clownfish", "clownfish"]), null);                  // "clownfish" is NOT "fish"
  assert.equal(c.match(["spiny lobster", "shark"]), "Shark");                        // any listed name may match, specific first
  const s = c.suggest(["spiny lobster", "lobster"]); assert.equal(s.name, "Spiny lobster"); assert.ok(!["#1", "#2", "#3"].includes(s.color));
});

function setupLabels(names, labels, onSave) {
  const store = new AnnotationStore([], { fps: 10, frameCount: 100 }), selection = new Selection(), cat = new LabelCatalog(labels);
  cat.setActive("Shark");                                                            // the user left "Shark" highlighted
  const api = { assistStatus: async () => ({ available: true, max_seconds: 10 }), assistPrepare: async () => ({ state: "ready", pct: 1 }), assistPrepareStatus: async () => ({ state: "ready", pct: 1 }),
    assistTrack: async function* () { yield { prompt: names[0], prompts: names, described: true }; yield { frame: 3, x: 1, y: 1, w: 5, h: 5 }; yield { frame: 4, x: 1, y: 1, w: 5, h: 5 }; },
    saveLabels: async l => { onSave?.(l); return l; } };
  return { store, cat, a: new SamAssist({ api, store, selection, labels: cat, videoId: "v", fps: 10 }) };
}

test("a SAM track is labelled with the AI's species, not whatever species was highlighted", async () => {
  const saved = [], { store, cat, a } = setupLabels(["spiny lobster", "lobster"], [{ name: "Shark", color: "#f00" }, { name: "Fish (unidentified)", color: "#ff0" }], l => saved.push(l));
  await a.init(); await a.requestAt(3, { x: 3, y: 3 });
  assert.deepEqual([...new Set(store.boxes.map(b => b.label))], ["Spiny lobster"]);
  assert.ok(cat.has("Spiny lobster") && saved.length === 1 && saved[0].length === 3);   // species created once and persisted
  assert.equal(cat.active, "Shark");                                                        // the user's selection is untouched
});

test("an existing species is reused and nothing new is created", async () => {
  const saved = [], { store, cat, a } = setupLabels(["fish"], [{ name: "Shark", color: "#f00" }, { name: "Fish (unidentified)", color: "#ff0" }], l => saved.push(l));
  await a.init(); await a.requestAt(3, { x: 3, y: 3 });
  assert.deepEqual([...new Set(store.boxes.map(b => b.label))], ["Fish (unidentified)"]); assert.equal(saved.length, 0);
});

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
