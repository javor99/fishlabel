import { $, esc, fmtTime } from "../util.js";
import { debounce, fmtClock, fmtSpan } from "../ui/format.js";
import { Toasts } from "../ui/Toasts.js";
import { UserChip } from "../ui/UserChip.js";
import { Dialog } from "../ui/Dialog.js";
import { EditLock } from "../annotator/EditLock.js";
import { AnnotationStore } from "../domain/AnnotationStore.js";
import { LabelCatalog } from "../domain/LabelCatalog.js";
import { Selection } from "../domain/Selection.js";
import { Viewport } from "../annotator/Viewport.js";
import { Player } from "../annotator/Player.js";
import { StageRenderer } from "../annotator/StageRenderer.js";
import { Timeline } from "../annotator/Timeline.js";
import { InteractionController } from "../annotator/InteractionController.js";
import { Commands } from "../annotator/Commands.js";
import { KeyboardController } from "../annotator/KeyboardController.js";
import { AutoSaver } from "../annotator/AutoSaver.js";
import { SamAssist } from "../annotator/SamAssist.js";
import { Enhancer } from "../annotator/Enhancer.js";
import { LabelPanel, SelectionPanel, BoxListPanel, LabelEditor, SimilarPanel } from "../annotator/panels.js";
import { SimilarSearch } from "../annotator/SimilarSearch.js";
import { nearestMoment, sceneJumpFrame } from "../annotator/similarHelpers.js";

const SHORTCUTS = [
  ["Space", "Play / pause"], ["← →", "Step one frame (Shift = 10)"], ["Home / End", "First / last frame"],
  ["S", "Toggle Magic click (SAM)"], ["L", "Timeline: one lane per species"], ["Esc", "Stop tracking · deselect"], ["1–9", "Pick species (relabels selection)"],
  ["D", "Copy box to next frame"], ["C", "Copy boxes from previous frame"], ["E", "Cut the track after this frame"],
  ["Tab", "Select next box"], ["Del", "Delete box (Shift = whole track)"], ["Ctrl Z", "Undo (Shift = redo)"],
  ["Wheel", "Zoom · right-drag or Space-drag to pan"], ["0", "Reset zoom"], ["?", "This help"],
];
const EXPORTS = [["csv", "CSV", "spreadsheet"], ["coco", "COCO JSON", "training"], ["yolo", "YOLO labels", "training"], ["frames", "Frame images", "JPEGs"]];

/** Composition of the annotator screen: builds the DOM, wires collaborators, runs the render loop. */
export class AnnotatorView {
  constructor(root, api, videoId, modal) { this.root = root; this.api = api; this.videoId = videoId; this.modal = modal; }

  async mount() {
    const { api, videoId, root } = this;
    document.body.classList.add("in-ann");
    root.innerHTML = `<div class="proc"><span class="spin"></span>Loading…</div>`;
    let video, boxes, labelList;
    try { [video, boxes, labelList] = await Promise.all([api.getVideo(videoId), api.getAnnotations(videoId), api.getLabels()]); }
    catch { root.innerHTML = `<div class="proc">Video not found. <a href="#/">Back to library</a></div>`; return; }
    if (this.dead) return;
    if (video.status !== "ready") {
      root.innerHTML = `<div class="proc"><span class="spin"></span>${video.status === "error" ? "Processing failed: " + esc(video.error) : `Video is still processing… <b>${Math.round(video.progress || 0)}%</b>`}<br><br><a href="#/">← Library</a></div>`;
      if (video.status !== "error") this.retry = setTimeout(() => this.mount(), 2000);
      return;
    }
    this.video = video;
    this.lock = new EditLock(api, videoId);
    try { await this.lock.acquire(); } catch { /* lock service unreachable: carry on, saves will say if it matters */ }
    if (this.dead) { this.lock.dispose(); return; }
    this.#renderShell();
    new UserChip($("#uchip"), this.api, this.modal).mount();
    this.#wire(video, boxes, labelList);
    this.#watchLock();
    this.#loop();
    this.assist.init();
    api.saveProgress(videoId, null).catch(() => {});       // marks "last opened"
  }

  #announced = null;

  /** Read-only mode: shown when someone else is editing (or took over). Everything editable is switched off in one place. */
  #watchLock() {
    const lock = this.lock, bar = $("#rolebar"), root = $(".ann");
    const apply = () => {
      const ro = !lock.editing;
      this.store.readOnly = ro; root.classList.toggle("ro", ro); bar.classList.toggle("hidden", !ro);
      if (!ro) return;
      const mine = lock.holder != null && lock.holder === this.api.me?.name;          // the "other editor" is your own account
      bar.innerHTML = mine
        ? `<span>👁 <b>Read-only</b> — this video is open for editing elsewhere on your account (another tab, browser or device). Close that one, or take over here.</span><button id="takeover" class="ghost">Take over here</button>`
        : `<span>👁 <b>Read-only</b> — ${esc(lock.holder ?? "someone")} is editing this video. You can look around and play it; editing unlocks as soon as they leave.</span>
        ${this.api.isAdmin ? '<button id="takeover" class="ghost">Take over</button>' : ""}`;
      $("#takeover")?.addEventListener("click", async () => { try { await this.api.lockForce(this.videoId); await lock.acquire(); location.reload(); } catch (e) { Toasts.show(e.message, { kind: "error" }); } });
    };
    lock.on("change", apply); lock.on("free", () => { Toasts.show("The video is free — reloading so you edit the latest version", { kind: "ok" }); location.reload(); });
    apply();
  }

  unmount() {
    this.dead = true; clearTimeout(this.retry); cancelAnimationFrame(this.raf);
    this.assist?.dispose(); this.assist?.cancel(); this.similar?.dispose();
    if (this.player) this.persist?.flush(this.player.frame);
    // release the edit lock only after the last save has landed, or the save would be refused
    (this.saver ? this.saver.flush() : Promise.resolve()).finally(() => this.lock?.dispose());
    this.saver?.dispose(); this.keys?.dispose(); this.ro?.disconnect(); this.player?.pause();
    document.removeEventListener("keydown", this.modalKey); document.removeEventListener("click", this.outside);
  }

  #wire(video, boxes, labelList) {
    const vidEl = $("#vid"), cv = $("#cv"), tl = $("#tl");
    const store = this.store = new AnnotationStore(boxes, { fps: video.fps, frameCount: video.frames });
    const labels = this.labels = new LabelCatalog(labelList), selection = new Selection();
    const viewport = new Viewport(video.width, video.height);
    const player = this.player = new Player(vidEl, { fps: video.fps, frameCount: video.frames, startFrame: video.last_frame || 0 });
    player.setSpeed(+$("#speed").value);
    const enhancer = new Enhancer(vidEl);
    const assist = this.assist = new SamAssist({ api: this.api, store, selection, labels, videoId: video.id, fps: video.fps, getPrompt: () => assist.info?.describer?.enabled ? "" : $("#sam-prompt")?.value.trim() })   // with AI naming on, the AI always names it;
    const similar = this.similar = new SimilarSearch({ api: this.api, videoId: video.id, fps: video.fps });
    const ctx = { store, viewport, selection, labels, player, assist };
    const interaction = new InteractionController(cv, ctx);
    const commands = new Commands({ ...ctx, notify: m => Toasts.show(m, { kind: "info", ms: 3800 }) });
    this.stage = new StageRenderer({ canvas: cv, video: vidEl, interaction, similar, ...ctx });
    this.timeline = new Timeline(tl, { store, player, tip: $("#tltip"), labels });
    this.saver = new AutoSaver({ api: this.api, videoId: video.id, store, onStatus: (t, bad) => this.#status(t, bad), onLost: e => this.lock?.lost(e.holder) });
    this.keys = new KeyboardController({ commands, player, store, interaction, labels, onHelp: () => this.#help(), onLanes: () => this.toggleLanes?.(),
      isBlocked: () => !this.modal.classList.contains("hidden") });
    this.persist = debounce(f => this.api.saveProgress(video.id, f).catch(() => {}), 1200);

    const editor = new LabelEditor(this.modal, { api: this.api, labels, store, player });
    const panels = [
      new LabelPanel($("#labs"), { ...ctx, commands, onEdit: () => editor.open() }),
      new SelectionPanel($("#selsec"), { ...ctx, commands, similar, canSearch: () => assist.available, duration: video.duration }),
      this.simPanel = new SimilarPanel($("#simcard"), { similar,
        onSelect: s => { player.pause(); player.seek(sceneJumpFrame(s, video.fps)); selection.clear(); },       // jump; the gold suggested box appears on the video
        onAdd: s => {                                                                   // keep the WHOLE match as a real label: every sighting, interpolated in between
          const label = similar.scan.scan.label, fps = video.fps;
          const track = store.createTrack(s.moments.map(m => ({ frame: Math.round(m.t * fps), x: m.box[0], y: m.box[1], w: m.box[2], h: m.box[3] })), label);
          if (track === null) return;
          selection.set(track); similar.mark(s, "accept");
          Toasts.show(`Added “${label}” for ${fmtSpan(s.duration)} (${fmtClock(s.start)} – ${fmtClock(s.end)})`, { kind: "ok", ms: 3200 });
          const n = similar.advance(); if (n) player.seek(sceneJumpFrame(n, fps));
        },
        onTrack: s => {                                                                 // add it AND let SAM follow it
          if (assist.busy) return Toasts.show("SAM is busy — wait for the current track to finish", { kind: "info" });
          const f0 = sceneJumpFrame(s, video.fps), b = nearestMoment(s, f0 / video.fps).box, name = (similar.scan.scan.label || "").toLowerCase().replace(/\s*\(.*\)/, "").trim();
          similar.mark(s, "accept"); player.seek(f0);
          assist.requestAt(f0, { x: b[0] + b[2] / 2, y: b[1] + b[3] / 2 }, { prompt: name || "sea creature", label: similar.scan.scan.label });
        },
        onReject: s => { similar.mark(s, "reject"); const n = similar.advance(); if (n) player.seek(sceneJumpFrame(n, video.fps)); } }),
      new BoxListPanel($("#blist"), ctx),
    ];
    const chips = () => {
      const tracks = store.index.tracks.size, auto = store.autoScreenTime(video.fps);
      $("#c-boxes").textContent = `${fmtSpan(store.screenTime(video.fps))} labelled`; $("#c-tracks").textContent = `${tracks} track${tracks === 1 ? "" : "s"}`;
      $("#c-auto").textContent = `✦ ${fmtSpan(auto)}`; $("#c-auto").classList.toggle("hidden", !auto);
      const e = Object.entries(store.screenTimeByLabel(video.fps)), tot = e.reduce((a, [, n]) => a + n, 0) || 1;
      $("#spec").innerHTML = e.map(([n, c]) => `<i title="${esc(n)} · ${fmtSpan(c)}" style="width:${100 * c / tot}%;background:${labels.colorOf(n)}"></i>`).join("");
    };
    const refresh = () => { panels.forEach(p => p.render()); $("#fin").value = player.frame; };
    [selection, labels].forEach(m => m.on("change", () => { refresh(); chips(); }));
    store.on("change", ({ live }) => { if (!live) { refresh(); } chips(); });
    player.on("frame", f => { refresh(); this.persist(f); });
    player.on("playstate", p => { $("#b-play").textContent = p ? "⏸" : "▶"; });
    refresh(); chips();
    similar.on("change", () => {                                              // scenes -> timeline lane
      const d = similar.scan, ok = d && d.scan.state === "done" && d.scenes.length;
      this.timeline.setOverlay(ok ? { label: `≈ ${d.scan.label.replace(/\s*\(.*\)/, "")}`, color: "#ffd166",
        spans: d.scenes.map(s => [Math.round(s.start * video.fps), Math.round(s.end * video.fps), s.verdict, s.start === similar.selectedStart]) } : null);
      if (d && d.scan.state === "done" && this.#announced !== d.scan.id) {
        this.#announced = d.scan.id;
        const first = d.scenes.find(s => !s.verdict);
        if (first && !similar.selected) { similar.select(first); player.seek(sceneJumpFrame(first, video.fps)); }          // go straight to the first suggestion
        Toasts.show(d.scenes.length ? `Found ${d.scenes.length} possible match${d.scenes.length === 1 ? "" : "es"} (${fmtSpan(d.screen_time_s)} on screen) — check the gold box` : "Search done: nothing else like this", { kind: "ok" });
      }
    });
    similar.init();

    // ----- SAM / Magic click card
    const samBtn = $("#b-sam"), samMsg = $("#sam-msg"), pr = $("#sam-prompt"), bar = $("#sam-bar i"); let hideT;
    try { pr.value = localStorage.getItem("fl_sam_prompt2") || ""; } catch { /* private mode */ }
    pr.oninput = () => { try { localStorage.setItem("fl_sam_prompt2", pr.value); } catch { /* ignore */ } };
    assist.on("state", s => {
      const ai = assist.info?.describer?.enabled ? assist.info.describer.model : null;
      samBtn.disabled = !assist.available; samBtn.classList.toggle("primary", assist.enabled); samBtn.setAttribute("aria-checked", assist.enabled);
      pr.classList.toggle("hidden", !!ai);                                   // AI names what you click: no box to type in (it is only a fallback without AI)
      pr.placeholder = ai ? "auto — AI names what you click" : "what to look for (fish, coral…)";
      $("#sam-info").innerHTML = assist.available
        ? `<span class="pill">${esc(assist.info.model || "SAM")} · ${esc(assist.info.device || "")}</span>${ai ? `<span class="pill" title="Frames you click are sent to OpenAI to name the object.">✦ AI naming · ${esc(ai)}</span>` : `<span class="pill">manual prompt</span>`}`
        : `<div class="sam-off" title="${esc(assist.info?.detail || "SAM worker offline")}"><span class="moon">🌙</span>
             <div><b>Magic click is resting</b><small>The GPU isn't running right now, so clicks can't be outlined automatically. Drawing boxes by hand works as usual. Reload this page once the GPU is back.</small></div></div>`;
      $(".magic").classList.toggle("off", !assist.available);
      const what = s.prompt ? ` “${s.prompt}”${s.described ? " ✦AI" : ""}` : "";
      const STAGE = { starting: "Starting…", describing: "Asking AI what this is…", finding: s.detail ? `${s.detail[0].toUpperCase()}${s.detail.slice(1)}${/^trying/.test(s.detail) ? "…" : ""}` : `SAM is finding${what || " it"}…`,
        uploading: `Sending the video to the GPU… ${Math.round(100 * (s.pct || 0))}% (only the first time)` };
      const text = s.phase === "waiting" ? (STAGE[s.stage] || "Working…")
        : s.phase === "tracking" ? `Tracking${what} · ${fmtSpan(s.seconds)} of ${fmtSpan(s.totalSeconds)} · Esc to stop` : s.phase === "error" ? s.message : (s.message || "");
      samMsg.textContent = text; samMsg.classList.toggle("bad", s.phase === "error");
      clearTimeout(hideT); samMsg.classList.toggle("on", !!text);
      if (s.phase === "idle" && text) hideT = setTimeout(() => samMsg.classList.remove("on"), 3200);
      bar.style.width = s.phase === "tracking" ? `${100 * s.count / s.total}%` : s.phase === "waiting" ? "6%" : "0";
      if (s.phase === "idle" && s.message && /tracked/.test(s.message)) Toasts.show(s.message, { kind: "ok" });
      if (s.phase === "error") Toasts.show(s.message, { kind: "err", ms: 6500 });
    });
    samBtn.onclick = () => assist.toggle();
    assist.on("prep", st => {                                  // background "light copy -> GPU" status
      const el = $("#sam-prep"); if (!el) return;
      el.className = "prep " + (st.state === "ready" ? "ok" : st.state === "error" ? "bad" : "busy");
      el.textContent = st.state === "ready" ? "Video ready on the GPU" : st.state === "error" ? `Couldn't prepare video: ${st.detail}`
        : `Preparing video for SAM… ${st.detail}${st.pct ? ` ${Math.round(100 * st.pct)}%` : ""}`;
    });

    // ----- toolbar
    const on = (id, fn) => $(id).onclick = fn;
    on("#b-first", () => player.seek(0)); on("#b-last", () => player.seek(video.frames - 1));
    on("#b-m1", () => player.step(-1)); on("#b-p1", () => player.step(1));
    on("#b-m10", () => player.step(-10)); on("#b-p10", () => player.step(10));
    on("#b-play", () => player.toggle()); on("#b-fit", () => commands.resetView());
    on("#b-enh", () => $("#enh").classList.toggle("hidden"));
    on("#b-help", () => this.#help());
    const lanesBtn = $("#b-lanes"), syncLanes = () => { lanesBtn.classList.toggle("primary", this.timeline.expanded); lanesBtn.textContent = "☰ Lanes"; lanesBtn.setAttribute("aria-pressed", this.timeline.expanded); };   // constant width; the highlight shows on/off
    this.toggleLanes = () => { this.timeline.toggle(); syncLanes(); }; lanesBtn.onclick = this.toggleLanes; syncLanes();
    on("#title", async () => { const n = await Dialog.prompt({ title: "Rename video", label: "Name", value: video.name, confirmLabel: "Rename" }); if (n && n !== video.name) { await this.api.renameVideo(video.id, n); video.name = n; $("#title").textContent = n; Toasts.show("Renamed", { kind: "ok" }); } });
    $("#speed").onchange = e => player.setSpeed(+e.target.value);
    $("#fin").onchange = e => player.seek(+e.target.value);
    const sliders = { "#eb": "b", "#ec": "c", "#es": "s" }, setSliders = v => Object.entries(sliders).forEach(([id, k]) => $(id).value = v[k]);
    setSliders(enhancer.v);
    Object.entries(sliders).forEach(([id, k]) => $(id).oninput = e => enhancer.set({ [k]: +e.target.value }));
    on("#eauto", () => { enhancer.set(Enhancer.PRESET); setSliders(enhancer.v); });
    on("#ereset", () => { enhancer.set(Enhancer.NEUTRAL); setSliders(enhancer.v); });
    // export menu
    const menu = $("#expmenu"); on("#b-export", e => { e.stopPropagation(); menu.classList.toggle("open"); });
    this.outside = () => menu.classList.remove("open"); document.addEventListener("click", this.outside);
    document.querySelectorAll("[data-exp]").forEach(b => b.onclick = async () => {
      menu.classList.remove("open"); await this.saver.flush();
      if (b.dataset.exp === "frames" && !await Dialog.confirm({ title: "Export every labelled frame as a JPEG?", message: "This can take a while when a lot of footage is labelled.", confirmLabel: "Export frames" })) return;
      Toasts.show(`Preparing ${b.dataset.exp.toUpperCase()} export…`); location.href = this.api.exportUrl(video.id, b.dataset.exp);
    });
    this.modalKey = e => { if (e.key === "Escape" && !this.modal.classList.contains("hidden")) this.modal.classList.add("hidden"); };
    document.addEventListener("keydown", this.modalKey);
    this.modal.onclick = e => { if (e.target === this.modal) this.modal.classList.add("hidden"); };

    this.ro = new ResizeObserver(() => this.#resize()); this.ro.observe($("#stage")); this.ro.observe(tl);
    this.#resize();
  }

  #status(t, bad) {
    const s = $("#save"); if (!s) return;
    s.textContent = t; s.classList.toggle("bad", !!bad); s.classList.toggle("busy", /Saving|Unsaved/.test(t));
  }
  #help() {
    this.modal.innerHTML = `<div class="box"><h3>Keyboard shortcuts</h3><div class="keys">${SHORTCUTS.map(([k, d]) => `<span>${k.split(" ").map(x => `<kbd>${esc(x)}</kbd>`).join(" ")}</span><span class="dim">${esc(d)}</span>`).join("")}</div>
      <div class="btnrow" style="margin-top:18px"><button class="primary" id="hclose">Got it</button></div></div>`;
    this.modal.classList.remove("hidden"); $("#hclose").onclick = () => this.modal.classList.add("hidden");
  }
  #resize() {
    const st = $("#stage"), dpr = devicePixelRatio || 1;
    this.stage.resize(st.clientWidth, st.clientHeight, dpr); this.timeline.resize(dpr);
  }
  #loop = () => {
    if (this.dead) return;
    this.raf = requestAnimationFrame(this.#loop);
    this.stage.render(); this.timeline.render();
    const t = $("#time"), txt = `frame ${String(this.player.frame).padStart(String(this.video.frames - 1).length, "\u2007")} / ${this.video.frames - 1} · ${fmtTime(this.player.time)}`;   // fixed width: the bar never changes size as digits change
    if (t.textContent !== txt) t.textContent = txt;
    const z = $("#zl"), zoom = this.stage.vp.zoom, zt = zoom > 1.01 ? zoom.toFixed(1) + "×" : "";
    if (z.textContent !== zt) { z.textContent = zt; z.classList.toggle("on", !!zt); }
  };

  #renderShell() {
    const v = this.video;
    this.root.innerHTML = `
    <div class="ann">
      <div class="top glass">
        <a href="#/" class="btn back">← Library</a>
        <h2 id="title" title="Click to rename" style="cursor:text">${esc(v.name)}</h2>
        <span class="dim" style="font-size:12px">${v.width}×${v.height} · ${v.fps.toFixed(2)} fps</span>
        <div class="mini"><span class="pill" id="c-boxes"></span><span class="pill" id="c-tracks"></span><span class="pill hidden" id="c-auto" style="color:var(--violet)" title="Boxes made by SAM — review them"></span></div>
        <span class="spacer"></span><span id="save" class="status">Saved ✓</span>
        <div class="menu" id="expmenu"><button id="b-export" class="primary">⇩ Export</button>
          <div class="pop">${EXPORTS.map(([k, n, s]) => `<button data-exp="${k}">${n}<small>${s}</small></button>`).join("")}</div></div>
        <button id="b-help" class="icon ghost" title="Keyboard shortcuts (?)">?</button><span id="uchip"></span>
      </div>
      <div id="rolebar" class="rolebar hidden" role="status"></div>
      <div class="main">
        <div class="left">
          <div class="stagebox"><div id="stage"><video id="vid" playsinline preload="auto" src="${this.api.videoUrl(v.id)}"></video><canvas id="cv"></canvas></div>
            <div id="sam-msg" class="hud"></div><div id="zl" class="hud"></div></div>
          <div class="tlwrap"><div class="tlscroll"><canvas id="tl"></canvas></div><div id="tltip"></div></div>
          <div class="enh glass hidden" id="enh">Brightness <input type="range" id="eb" min=".5" max="2.5" step=".05">
            Contrast <input type="range" id="ec" min=".5" max="3" step=".05"> Saturation <input type="range" id="es" min="0" max="3" step=".05">
            <button id="eauto">Auto-enhance</button><button id="ereset">Reset</button></div>
          <div class="ctl glass">
            <button id="b-first" title="First frame (Home)">⏮</button><button id="b-m10" title="−10 frames (Shift+←)">−10</button>
            <button id="b-m1" title="Previous frame (←)">◀</button><button id="b-play" class="primary" title="Play/pause (Space)" style="min-width:52px">▶</button>
            <button id="b-p1" title="Next frame (→)">▶</button><button id="b-p10" title="+10 frames (Shift+→)">+10</button><button id="b-last" title="Last frame (End)">⏭</button>
            <select id="speed" title="Playback speed"><option>0.1</option><option>0.25</option><option selected>0.5</option><option>1</option><option>2</option></select><span class="dim">×</span>
            <input type="number" id="fin" min="0" max="${v.frames - 1}" title="Jump to frame">
            <span class="time" id="time"></span><span class="spacer"></span>
            <button id="b-lanes" title="Timeline: one lane per species (L)">☰ Lanes</button>
            <button id="b-enh" title="Brighten murky water">🎛 Enhance</button><button id="b-fit" title="Reset zoom (0)">Fit</button>
          </div>
        </div>
        <aside>
          <section class="card2 glass magic"><h3>✦ Magic click <button id="b-sam" class="sw2" role="switch" aria-checked="false" title="Toggle (S)" disabled></button></h3>
            <input id="sam-prompt" maxlength="80" placeholder="auto">
            <div id="sam-bar"><i></i></div>
            <div class="hint">Click any fish, coral or creature. AI names it, SAM outlines it and follows it up to 10 s. Drag to draw by hand instead.</div>
            <div class="btnrow" style="margin-top:8px" id="sam-info"></div><div class="prep" id="sam-prep"></div></section>
          <section class="card2 glass"><h3>Species <button id="b-labels">Edit</button></h3><div id="labs"></div><div class="spec2" id="spec" style="margin-top:10px"></div></section>
          <section class="card2 glass" id="selsec"></section>
          <section class="card2 glass hidden" id="simcard"></section>
          <section class="card2 glass"><h3>In this frame</h3><div class="blist" id="blist"></div></section>
        </aside>
      </div>
    </div>`;
  }
}
