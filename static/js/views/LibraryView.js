import { $, esc } from "../util.js";
import { ago, countUp, dur, fmtSpan } from "../ui/format.js";
import { Toasts } from "../ui/Toasts.js";
import { UserChip } from "../ui/UserChip.js";
import { Dialog } from "../ui/Dialog.js";

const FISH = `<svg viewBox="0 0 120 60" fill="currentColor"><g transform="translate(120 0) scale(-1 1)">
  <path class="tail" d="M88 30 L119 9 Q111 30 119 51Z"/><path d="M8 30C26 4 70 2 94 30 70 58 26 56 8 30Z"/>
  <path d="M50 10Q62-4 74 12Z" opacity=".7"/><path d="M48 50Q58 60 68 48Z" opacity=".6"/>
  <circle cx="28" cy="26" r="3.4" fill="#04121d"/><circle cx="29" cy="25" r="1.1" fill="#fff"/></g></svg>`;
const SCHOOL = [ // [width, top%, opacity, duration s, delay s, colour]
  [92, 14, .9, 26, -4, "#5ee7ff"], [58, 46, .6, 34, -19, "#2ec4b6"], [74, 70, .75, 30, -11, "#ffd166"],
  [40, 28, .4, 44, -30, "#a78bfa"], [50, 82, .5, 38, -7, "#ff8aa0"]];

const EVENT = {
  uploaded: { icon: "⬆", c: "var(--aqua)", text: e => `Uploaded ${name(e)}` },
  annotated: { icon: "✎", c: "var(--teal)", text: e => `Annotated ${name(e)} ${annotatedDetail(e.detail)}` },
  sam_track: { icon: "✦", c: "var(--violet)", text: e => `SAM tracked “${esc(e.detail.prompt || "object")}” in ${name(e)}` },
  exported: { icon: "⇩", c: "var(--sun)", text: e => `Exported ${name(e)} as ${esc((e.detail.format || "").toUpperCase())}` },
  renamed: { icon: "✐", c: "var(--dim)", text: e => `Renamed “${esc(e.detail.from)}” → ${name(e)}` },
  deleted: { icon: "🗑", c: "var(--coral)", text: e => `Deleted ${name(e)}` },
  similar_search: { icon: "🔎", c: "var(--sun)", text: e => `Searched ${name(e)} for more “${esc(e.detail.label)}” — ${e.detail.scenes} scene${e.detail.scenes === 1 ? "" : "s"}, ${fmtSpan(e.detail.seconds)} on screen` },
};
const name = e => `<b>${esc(e.video_name)}</b>`;
function annotatedDetail(d) {
  const p = [];
  if (d.seconds) p.push(`+${fmtSpan(d.seconds)} labelled`); else if (d.added) p.push("added labels");
  if (d.removed_seconds) p.push(`−${fmtSpan(d.removed_seconds)}`); else if (d.removed) p.push("removed labels");
  if (d.edited) p.push("adjusted");
  if (d.auto_seconds) p.push(`${fmtSpan(d.auto_seconds)} by SAM ✦`); else if (d.auto) p.push("by SAM ✦");
  return p.length ? `<span class="dim">· ${p.join(" · ")}</span>` : "";
}

/** Video library: hero, live stats, resume, upload, searchable grid, permanent activity history. */
export class LibraryView {
  #timer = null; #drag = 0; #off = []; #sig = {}; #seenV = new Set(); #seenE = new Set(); #clock = null;
  constructor(root, api, modal) { this.root = root; this.api = api; this.modal = modal; this.q = ""; this.sort = "recent"; this.videos = []; this.labels = []; this.events = []; this.first = true; }

  mount() {
    document.body.classList.remove("in-ann");
    this.root.innerHTML = `
    <div class="lib">
      <div class="nav"><div class="logo"><span class="mark">🐟</span><span>Fish<b>Label</b></span></div><span class="spacer"></span>
        <span class="pill" id="count"></span><span id="uchip"></span></div>
      <section class="hero">
        <div class="swim">${SCHOOL.map(([w, t, o, d, dl, c]) => `<div class="fish" style="--w:${w}px;top:${t}%;--o:${o};--t:${d}s;--d:${dl}s;color:${c}">${FISH}</div>`).join("")}</div>
        <h1>Label the <em>deep</em>,<br>one click at a time.</h1>
        <p>Upload underwater footage, click any fish, coral or octopus — AI names it, SAM 3.1 outlines and follows it. Everything you do is saved here.</p>
        <div class="cta"><button class="primary" id="upbtn">⬆ Upload video</button><button id="tourbtn" class="ghost">Browse library ↓</button></div>
      </section>
      <div class="stats" id="stats"></div>
      <div class="cols">
        <main>
          <div id="resume"></div>
          <div class="drop" id="drop"><span class="ico">🌊</span><div class="big">Drop videos to dive in</div>
            <div>or click to browse · MP4, MOV, MKV, AVI, WebM · any size</div><input type="file" id="file" accept="video/*" multiple hidden></div>
          <div class="uploads" id="uploads"></div>
          <div class="sect" id="library"><h2>Your library</h2><span class="spacer"></span></div>
          <div class="bar"><div class="search"><input id="q" placeholder="Search videos…" autocomplete="off"></div>
            <div class="seg" id="sort"><button data-s="recent" class="on">Recent</button><button data-s="name">Name</button><button data-s="work">Most work</button></div></div>
          <div class="grid" id="grid"></div>
        </main>
        <aside class="glass feed"><h2>History</h2><div class="dim" style="font-size:12px;margin-bottom:6px">Everything you've done, saved permanently.</div><div id="feed"></div></aside>
      </div>
    </div>
    <div class="dropall" id="dropall"><span>🌊</span>Drop to upload</div>`;
    new UserChip($("#uchip"), this.api, this.modal).mount();
    const file = $("#file");
    $("#upbtn").onclick = $("#drop").onclick = () => file.click();
    $("#tourbtn").onclick = () => $("#library").scrollIntoView({ behavior: "smooth", block: "start" });
    file.onchange = () => { [...file.files].forEach(f => this.#upload(f)); file.value = ""; };
    $("#q").oninput = e => { this.q = e.target.value.toLowerCase(); this.#renderGrid(); };
    $("#sort").onclick = e => { const b = e.target.closest("button"); if (!b) return; this.sort = b.dataset.s; document.querySelectorAll("#sort button").forEach(x => x.classList.toggle("on", x === b)); this.#renderGrid(); };
    // drop anywhere on the page
    const on = (t, f) => { addEventListener(t, f); this.#off.push(() => removeEventListener(t, f)); };
    on("dragenter", e => { if (e.dataTransfer?.types?.includes("Files")) { this.#drag++; $("#dropall")?.classList.add("on"); } });
    on("dragleave", () => { if (--this.#drag <= 0) { this.#drag = 0; $("#dropall")?.classList.remove("on"); } });
    on("dragover", e => e.preventDefault());
    on("drop", e => { e.preventDefault(); this.#drag = 0; $("#dropall")?.classList.remove("on");
      [...(e.dataTransfer?.files || [])].filter(f => f.type.startsWith("video") || /\.(mp4|mov|mkv|avi|m4v|webm|mts)$/i.test(f.name)).forEach(f => this.#upload(f)); });
    $("#grid").innerHTML = Array.from({ length: 4 }, () => `<div class="card glass"><div class="th shimmer"></div><div class="bd"><div class="shimmer" style="height:18px;border-radius:8px"></div><div class="shimmer" style="height:12px;width:60%;border-radius:8px"></div></div></div>`).join("");
    this.#load();
  }
  unmount() { clearTimeout(this.#timer); clearInterval(this.#clock); this.dead = true; this.#off.forEach(f => f()); }

  async #upload(f) {
    const el = document.createElement("div"); el.className = "up glass";
    el.innerHTML = `<div class="ring" data-t="0"></div><div style="min-width:0"><div style="font-weight:600;overflow:hidden;text-overflow:ellipsis;white-space:nowrap">${esc(f.name)}</div><div class="dim" style="font-size:12px">${(f.size / 1e6).toFixed(1)} MB · uploading…</div></div>`;
    $("#uploads")?.appendChild(el);
    try {
      await this.api.upload(f, p => { const r = $(".ring", el); r.style.setProperty("--p", p * 100); r.dataset.t = Math.round(p * 100); });
      el.remove(); Toasts.show(`${f.name} uploaded — processing…`, { kind: "ok" }); this.#load();
    } catch (e) { el.remove(); Toasts.show(`Upload failed: ${e.message.slice(0, 120)}`, { kind: "err" }); }
  }

  async #load() {
    if (this.dead) return;
    try {
      [this.videos, this.labels, this.events] = await Promise.all([this.api.listVideos(), this.api.getLabels(), this.api.activity(30)]);
    } catch { Toasts.show("Couldn't reach the server", { kind: "err" }); return; }
    if (this.dead) return;
    // only touch the DOM for parts whose data actually changed (polling must not make everything flash)
    const changed = (k, v) => { const s = JSON.stringify(v); if (this.#sig[k] === s) return false; this.#sig[k] = s; return true; };
    if (changed("stats", this.videos.map(v => [v.id, v.duration, v.labelled_seconds, v.auto_seconds]))) this.#renderStats();
    if (changed("resume", this.videos.map(v => [v.id, v.status, v.last_frame, v.last_opened, v.label_seconds]))) this.#renderResume();
    if (changed("grid", [this.videos, this.labels])) this.#renderGrid();
    if (changed("feed", this.events)) this.#renderFeed();
    clearInterval(this.#clock); this.#clock = setInterval(() => { this.#renderResume(); this.#renderFeed(); }, 60000);   // keep "5 min ago" fresh, silently
    $("#count") && ($("#count").textContent = `${this.videos.length} video${this.videos.length === 1 ? "" : "s"}`);
    clearTimeout(this.#timer);
    // fast while something converts; otherwise a gentle poll so teammates' work and "X is editing" badges stay current
    this.#timer = setTimeout(() => this.#load(), this.videos.some(v => v.status === "processing") ? 2500 : 12000);
    this.first = false;
  }
  #color(n) { return this.labels.find(l => l.name === n)?.color || "#7aa"; }

  #renderStats() {
    const v = this.videos, sum = k => v.reduce((a, x) => a + (x[k] || 0), 0), secs = v.reduce((a, x) => a + (x.duration || 0), 0);
    const tiles = [["🎞", "Videos", v.length, "var(--aqua)"], ["⏱", "Footage", null, "var(--sea)", fmtSpan(secs)],
                   ["▢", "Time labelled", null, "var(--teal)", fmtSpan(sum("labelled_seconds"))], ["✦", "Tracked by SAM", null, "var(--violet)", fmtSpan(sum("auto_seconds"))]];
    $("#stats").innerHTML = tiles.map(([i, l, n, c, txt]) => `<div class="stat glass" style="--c:${c}"><span class="i">${i}</span><div class="n">${txt ?? 0}</div><div class="l">${l}</div></div>`).join("");
    if (this.first) document.querySelectorAll("#stats .n").forEach((el, i) => { if (tiles[i][2] !== null) countUp(el, tiles[i][2]); });
    else document.querySelectorAll("#stats .n").forEach((el, i) => { if (tiles[i][2] !== null) el.textContent = tiles[i][2].toLocaleString(); });
  }

  #renderResume() {
    const el = $("#resume"), r = this.videos.filter(v => v.status === "ready" && v.last_opened).sort((a, b) => b.last_opened - a.last_opened)[0];
    if (!r) { el.innerHTML = ""; return; }
    const pct = Math.round(100 * r.last_frame / Math.max(1, r.frames - 1));
    el.innerHTML = `<a href="#/v/${r.id}" class="resume glass"><div class="th" style="background-image:url(${this.api.thumbUrl(r.id)})"><div class="playbadge"><i>▶</i></div></div>
      <div class="bd"><span class="tag">Continue where you left off</span><h3>${esc(r.name)}</h3>
        <div class="dim">Frame ${r.last_frame.toLocaleString()} of ${(r.frames - 1).toLocaleString()} · ${dur(r.last_frame / r.fps)} / ${dur(r.duration)} · opened ${ago(r.last_opened)}</div>
        <div class="where"><i style="width:${pct}%"></i></div>${this.#chips(r)}
        <div><span class="btn primary" style="display:inline-flex;padding:9px 18px;border-radius:12px;font-weight:600">Resume annotating →</span></div></div></a>`;
  }

  #chips(v) {
    const e = Object.entries(v.label_seconds || {}).sort((a, b) => b[1] - a[1]);
    if (!e.length) return `<div class="dim" style="font-size:12px">No annotations yet</div>`;
    return `<div class="spec">${e.map(([n, c]) => `<i title="${esc(n)}: ${fmtSpan(c)}" style="flex:${c};background:${this.#color(n)}"></i>`).join("")}</div>
      <div class="chips">${e.slice(0, 3).map(([n, c]) => `<span class="chip"><s style="background:${this.#color(n)}"></s>${esc(n.replace(/\s*\(.*\)/, ""))} ${fmtSpan(c)}</span>`).join("")}${e.length > 3 ? `<span class="chip">+${e.length - 3} more</span>` : ""}</div>`;
  }

  #renderGrid() {
    const grid = $("#grid"); if (!grid) return;
    let list = this.videos.filter(v => v.name.toLowerCase().includes(this.q));
    const by = { recent: (a, b) => (b.last_opened || b.created) - (a.last_opened || a.created), name: (a, b) => a.name.localeCompare(b.name), work: (a, b) => b.labelled_seconds - a.labelled_seconds };
    list = list.sort(by[this.sort]);
    if (!list.length) {
      grid.innerHTML = `<div class="empty" style="grid-column:1/-1"><svg viewBox="0 0 200 120" fill="none"><circle cx="160" cy="24" r="6" stroke="#5ee7ff" opacity=".5"/><circle cx="174" cy="44" r="3.5" stroke="#5ee7ff" opacity=".4"/><circle cx="148" cy="52" r="2.5" stroke="#5ee7ff" opacity=".3"/>
        <g transform="translate(34 40)" fill="#2ec4b6"><path d="M96 40L126 18Q118 40 126 62Z"/><path d="M8 40C30 6 84 4 104 40 84 76 30 74 8 40Z" fill="#37b5ff"/><circle cx="34" cy="34" r="4" fill="#04121d"/></g></svg>
        <h3>${this.videos.length ? "No videos match" : "Your reef is empty"}</h3><div>${this.videos.length ? "Try a different search." : "Upload your first underwater video to start labelling."}</div></div>`;
      return;
    }
    grid.innerHTML = list.map((v, i) => this.#card(v, i)).join("");
    list.forEach(v => this.#seenV.add(v.id));
    grid.onclick = async e => {
      const b = e.target.closest("button[data-act]"); if (!b) return;
      const id = b.closest(".card").dataset.id, v = this.videos.find(x => x.id === id);
      if (b.dataset.act === "del" && await Dialog.confirm({ title: `Delete “${v.name}”?`, danger: true, confirmLabel: "Delete video",
        message: `The video and all of its annotations (${fmtSpan(v.labelled_seconds || 0)} labelled) will be permanently removed. This can't be undone.` })) {
        try { await this.api.deleteVideo(id); Toasts.show("Video deleted"); } catch (err) { Toasts.show(err.message.slice(0, 120), { kind: "err" }); } this.#load(); }
      if (b.dataset.act === "rename") { const n = await Dialog.prompt({ title: "Rename video", label: "Name", value: v.name, confirmLabel: "Rename" }); if (n && n !== v.name) { await this.api.renameVideo(id, n); this.#load(); } }
    };
    grid.querySelectorAll(".card[data-ready] .th").forEach(th => this.#hoverPreview(th));
  }

  #card(v, i) {
    const ready = v.status === "ready", pct = ready ? 100 * v.last_frame / Math.max(1, v.frames - 1) : 0;
    return `<div class="card glass${this.#seenV.has(v.id) ? "" : " enter"}" data-id="${v.id}" ${ready ? "data-ready" : ""} style="--i:${Math.min(i, 12)}">
      <a href="${ready ? `#/v/${v.id}` : "#"}" class="th" data-t="${ready ? v.last_frame / v.fps : 0}">
        ${v.editing_by ? `<span class="badge-edit${v.editing_me || v.editing_by === this.api.me?.name ? " me" : ""}">✎ ${v.editing_me ? "You are editing" : v.editing_by === this.api.me?.name ? "Open in another window" : `${esc(v.editing_by)} is editing`}</span>` : ""}
        ${ready ? `<img src="${this.api.thumbUrl(v.id)}" alt="" loading="lazy"><span class="dur">${dur(v.duration)}</span>${v.last_opened ? `<div class="where"><i style="width:${pct}%"></i></div>` : ""}`
          : v.status === "processing" ? `<div class="state shimmer"><span class="procbox"><span class="spin"></span>Processing… <b>${Math.round(v.progress || 0)}%</b><i class="procbar"><u style="width:${v.progress || 0}%"></u></i></span></div>` : `<div class="state" style="color:var(--danger)">Processing failed</div>`}</a>
      <div class="bd"><div class="nm" title="${esc(v.name)}">${esc(v.name)}</div>${v.owner ? `<div class="byline">by ${esc(v.owner)}</div>` : ""}
        ${ready ? `<div class="meta"><span class="pill">${v.width}×${v.height}</span><span class="pill">${v.fps.toFixed(0)} fps</span><span class="pill">${fmtSpan(v.labelled_seconds)} labelled</span>${v.auto_seconds ? `<span class="pill" style="color:var(--violet)" title="tracked by SAM">✦ ${fmtSpan(v.auto_seconds)}</span>` : ""}</div>${this.#chips(v)}` : ""}
        ${v.status === "error" ? `<div class="pill err" title="${esc(v.error)}">${esc((v.error || "").slice(0, 70))}</div>` : ""}
        <div class="row">${ready ? `<a href="#/v/${v.id}" style="flex:1;display:flex"><button class="primary" style="flex:1">${v.n_boxes ? "Continue" : "Annotate"}</button></a>` : ""}
          <button data-act="rename" class="icon ghost" title="Rename">✎</button><button class="danger icon ghost" data-act="del" title="Delete">🗑</button></div></div></div>`;
  }

  #hoverPreview(th) {          // tiny muted preview that starts where you left off
    let vid, t;
    th.onmouseenter = () => { t = setTimeout(() => {
      vid = document.createElement("video"); vid.muted = true; vid.loop = true; vid.playsInline = true; vid.preload = "metadata";
      vid.src = this.api.videoUrl(th.closest(".card").dataset.id); vid.currentTime = +th.dataset.t || 0;
      vid.play().catch(() => {}); th.insertBefore(vid, th.firstChild.nextSibling); }, 350); };
    th.onmouseleave = () => { clearTimeout(t); vid?.remove(); vid = null; };
  }

  #renderFeed() {
    const f = $("#feed"); if (!f) return;
    f.innerHTML = this.events.map((e, i) => {
      const k = EVENT[e.kind] || EVENT.annotated, body = `<div class="ic" style="--c:${k.c}">${k.icon}</div><div class="tx">${k.text(e)}<div class="tm">${e.actor ? `<b>${esc(e.actor)}</b> · ` : ""}${ago(e.ts)}</div></div>`;
      const enter = this.#seenE.has(e.id) ? "" : " enter", delay = `style="animation-delay:${Math.min(i, 8) * 30}ms"`;
      return e.video_exists && e.kind !== "deleted" ? `<a class="ev${enter}" href="#/v/${e.video_id}" ${delay}>${body}</a>` : `<div class="ev${enter} ${e.video_exists ? "" : "gone"}" ${delay}>${body}</div>`;
    }).join("") || `<div class="dim" style="padding:20px 0">Nothing yet — upload a video and your work will appear here.</div>`;
    this.events.forEach(e => this.#seenE.add(e.id));
  }
}
