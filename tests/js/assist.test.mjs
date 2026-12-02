import test from "node:test";
import assert from "node:assert/strict";
import { readNdjson } from "../../static/js/annotator/NdjsonReader.js";
import { SamAssist } from "../../static/js/annotator/SamAssist.js";
import { AnnotationStore } from "../../static/js/domain/AnnotationStore.js";
import { Selection } from "../../static/js/domain/Selection.js";
import { LabelCatalog } from "../../static/js/domain/LabelCatalog.js";

const streamOf = chunks => new Response(new ReadableStream({ start(c) { chunks.forEach(x => c.enqueue(new TextEncoder().encode(x))); c.close(); } }));

// What: The reader of line-delimited JSON handles lines split across network chunks.
// How: Feeds three chunks that cut a line in the middle and checks the three objects come out whole.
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

// What: One click makes one automatic track, selects it, and one undo removes all of it.
// How: A fake stream yields 5 boxes. Checks every box is auto, shares the selected track and has the label, the last is marked end, the phases go waiting, tracking, idle, then undo empties the store.
test("click creates one auto track, selects it, and undo removes all of it in one step", async () => {
  const { store, selection, a } = setup(async function* () { for (let i = 0; i < 5; i++) yield { frame: 3 + i, x: i, y: 1, w: 10, h: 10, end: i === 4 }; });
  await a.init(); const phases = []; a.on("state", s => phases.push(s.phase));
  await a.requestAt(3, { x: 5, y: 5 });
  assert.equal(store.boxes.length, 5); assert.ok(store.boxes.every(b => b.auto && b.track === selection.track && b.label === "Shark"));
  assert.equal(store.boxes[4].end, true); assert.deepEqual([...new Set(phases)], ["waiting", "tracking", "idle"]);
  store.undo(); assert.equal(store.boxes.length, 0);
});

// What: Errors are shown and add nothing; cancelling keeps the part already tracked.
// How: First a stream throws 'No object found' (phase error, no boxes). Then a stream is cancelled after two boxes and both must remain.
test("errors are reported, nothing is added; cancel keeps partial track", async () => {
  let s = setup(async function* () { throw new Error("No object found at that point"); });
  await s.a.init(); let last; s.a.on("state", x => last = x); await s.a.requestAt(0, { x: 1, y: 1 });
  assert.equal(last.phase, "error"); assert.equal(s.store.boxes.length, 0);
  s = setup(async function* (id, c, signal) { yield { frame: 0, x: 0, y: 0, w: 5, h: 5 }; yield { frame: 1, x: 0, y: 0, w: 5, h: 5 }; s.a.cancel(); if (signal.aborted) throw Object.assign(new Error("x"), { name: "AbortError" }); });
  await s.a.init(); await s.a.requestAt(0, { x: 1, y: 1 }); assert.equal(s.store.boxes.length, 2);
});

// What: Clicks do nothing before assist is initialised.
// How: Calls requestAt before init() and expects false.
test("disabled or busy assist ignores clicks", async () => {
  const s = setup(async function* () { yield { frame: 0, x: 0, y: 0, w: 5, h: 5 }; });
  assert.equal(await s.a.requestAt(0, { x: 1, y: 1 }), false);   // before init => not enabled
});

// What: The info line with the prompt is displayed but not stored as a box.
// How: Stream yields a prompt line and two boxes. Checks 2 boxes, lastPrompt, and a state event and message showing the name.
test("prompt info line is shown, not stored as a box", async () => {
  const { store, a } = setup(async function* () { yield { prompt: "octopus", described: true }; yield { frame: 2, x: 1, y: 1, w: 5, h: 5 }; yield { frame: 3, x: 1, y: 1, w: 5, h: 5 }; });
  await a.init(); const seen = []; a.on("state", s => seen.push(s));
  await a.requestAt(2, { x: 3, y: 3 });
  assert.equal(store.boxes.length, 2); assert.equal(a.lastPrompt, "octopus");
  assert.ok(seen.some(s => s.phase === "tracking" && s.prompt === "octopus" && s.described));
  assert.match(seen.at(-1).message, /octopus/);
});

// What: Stage events update the status in order, and keep-alive pings are ignored.
// How: Yields starting, describing, uploading (40%), a ping, finding. Checks the stages seen, the uploading percent and one box.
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

// What: A network failure shows a plain message, not the browser's raw error.
// How: Throws a TypeError like fetch does and checks the message mentions losing the connection and not 'NetworkError'.
test("a dropped connection is explained in plain words", async () => {
  const { a } = setup(async function* () { throw new TypeError("NetworkError when attempting to fetch resource."); });
  await a.init(); let last; a.on("state", s => last = s); await a.requestAt(0, { x: 1, y: 1 });
  assert.equal(last.phase, "error"); assert.match(last.message, /Lost the connection to FishLabel/); assert.doesNotMatch(last.message, /NetworkError/);
});

// What: Opening a video prepares it in the background and reports progress until ready.
// How: A fake API returns preparing at 20% and 70%, then ready. After about 2.4 s of polling, one prepare was started and the 'prep' events match.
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

// What: Label matching is exact (tolerating case, plural and brackets) and never turns a specific name into a generic one.
// How: Checks several names against a catalogue, such as 'clownfish' not matching 'fish', and that suggest() makes a new capitalised species with a new colour.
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

// What: A SAM track gets the AI's species, not the species highlighted in the list.
// How: Highlights Shark, returns 'spiny lobster' from the AI and checks all boxes are 'Spiny lobster', the species was created and saved once, and the highlighted one is unchanged.
test("a SAM track is labelled with the AI's species, not whatever species was highlighted", async () => {
  const saved = [], { store, cat, a } = setupLabels(["spiny lobster", "lobster"], [{ name: "Shark", color: "#f00" }, { name: "Fish (unidentified)", color: "#ff0" }], l => saved.push(l));
  await a.init(); await a.requestAt(3, { x: 3, y: 3 });
  assert.deepEqual([...new Set(store.boxes.map(b => b.label))], ["Spiny lobster"]);
  assert.ok(cat.has("Spiny lobster") && saved.length === 1 && saved[0].length === 3);   // species created once and persisted
  assert.equal(cat.active, "Shark");                                                        // the user's selection is untouched
});

// What: If the AI's name matches an existing species it is reused and nothing new is created.
// How: Returns 'fish' and checks the boxes get 'Fish (unidentified)' and nothing was saved.
test("an existing species is reused and nothing new is created", async () => {
  const saved = [], { store, cat, a } = setupLabels(["fish"], [{ name: "Shark", color: "#f00" }, { name: "Fish (unidentified)", color: "#ff0" }], l => saved.push(l));
  await a.init(); await a.requestAt(3, { x: 3, y: 3 });
  assert.deepEqual([...new Set(store.boxes.map(b => b.label))], ["Fish (unidentified)"]); assert.equal(saved.length, 0);
});

// What: A generic name ("fish") must not hide the AI's specific one ("wrasse").
// How: AI returns ["wrasse","fish"] with "Fish (unidentified)" in the list; expects a new "Wrasse" species, not the generic one.
test("a specific AI name wins over the generic 'fish'", async () => {
  const saved = [], { store, cat, a } = setupLabels(["wrasse", "fish"], [{ name: "Shark", color: "#f00" }, { name: "Fish (unidentified)", color: "#ff0" }], l => saved.push(l));
  await a.init(); await a.requestAt(3, { x: 3, y: 3 });
  assert.deepEqual([...new Set(store.boxes.map(b => b.label))], ["Wrasse"]); assert.ok(cat.has("Wrasse"));
});

// What: When the tracker restarts with a longer track under another name, the short one is replaced and relabelled.
// How: Stream gives 2 boxes, a restart naming 'european lobster', then 5 boxes. Expects only the 5 boxes, labelled 'European lobster'.
test("a restart replaces the short track with the longer one and relabels it", async () => {
  const saved = [];
  const store = new AnnotationStore([], { fps: 10, frameCount: 100 }), selection = new Selection(), cat = new LabelCatalog([{ name: "Shark", color: "#f00" }]);
  const api = { assistStatus: async () => ({ available: true, max_seconds: 10 }), assistPrepare: async () => ({ state: "ready", pct: 1 }), assistPrepareStatus: async () => ({ state: "ready", pct: 1 }),
    assistTrack: async function* () {
      yield { prompt: "spiny lobster", prompts: ["spiny lobster"], described: true };
      yield { frame: 3, x: 1, y: 1, w: 5, h: 5 }; yield { frame: 4, x: 1, y: 1, w: 5, h: 5 };
      yield { restart: true, prompt: "european lobster" };
      for (let f = 3; f < 8; f++) yield { frame: f, x: 2, y: 2, w: 5, h: 5 };
    }, saveLabels: async l => { saved.push(l); return l; } };
  const a = new SamAssist({ api, store, selection, labels: cat, videoId: "v", fps: 10 });
  await a.init(); await a.requestAt(3, { x: 3, y: 3 });
  assert.equal(store.boxes.length, 5); assert.deepEqual([...new Set(store.boxes.map(b => b.label))], ["European lobster"]);
  assert.equal(new Set(store.boxes.map(b => b.track)).size, 1);
});

// What: When the AI says the track slid onto another creature, the rest of the track is dropped and the message says so.
// How: 6 boxes (frames 3-8) then a cut_after at frame 5. Expects only frames 3-5 left, the last one marked as the end, and a message naming the cut.
test("a cut from the AI trims the track after that frame", async () => {
  const store = new AnnotationStore([], { fps: 10, frameCount: 100 }), selection = new Selection(), cat = new LabelCatalog([{ name: "Shark", color: "#f00" }]);
  const api = { assistStatus: async () => ({ available: true, max_seconds: 10 }), assistPrepare: async () => ({ state: "ready", pct: 1 }), assistPrepareStatus: async () => ({ state: "ready", pct: 1 }),
    assistTrack: async function* () { for (let f = 3; f < 9; f++) yield { frame: f, x: 1, y: 1, w: 5, h: 5 }; yield { cut_after: 5, reason: "moved onto a different creature" }; }, saveLabels: async l => l };
  const a = new SamAssist({ api, store, selection, labels: cat, videoId: "v", fps: 10 }); let last;
  a.on("state", s => last = s); await a.init(); await a.requestAt(3, { x: 3, y: 3 });
  assert.deepEqual(store.boxes.map(b => b.frame).sort((x, y) => x - y), [3, 4, 5]); assert.ok(store.boxes.find(b => b.frame === 5).end);
  assert.match(last.message, /different creature/);
});
