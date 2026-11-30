/** All HTTP knowledge lives here; the rest of the app talks to this class. */
import { readNdjson } from "./annotator/NdjsonReader.js";

/** Session expired or never started: the server answers 401 -> go to the login page (once). */
let leaving = false;
export function toLogin() { if (!leaving) { leaving = true; location.href = "/login"; } }
const detail = async r => { const t = await r.text(); try { return JSON.parse(t).detail ?? t; } catch { return t || r.statusText; } };

export class ApiClient {
  me = null;                                           // {id, name, role} once signed in
  async #json(url, { method = "GET", body } = {}) {
    const r = await fetch(url, body === undefined ? { method } : { method, headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
    if (r.status === 401) toLogin();
    if (!r.ok) throw Object.assign(new Error(await detail(r)), { status: r.status });
    return r.json();
  }
  lockTokens = {};                                     // videoId -> edit-lock token, sent with every save
  /** Take the editing lock. 423 means someone else has it (the error carries .status and the holder in .message). */
  async lockAcquire(id, tab) {
    const r = await fetch(`/api/videos/${id}/lock`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ tab }) });
    if (r.status === 401) toLogin();
    const d = await r.json().catch(() => ({}));
    if (!r.ok) throw Object.assign(new Error(d.detail ?? r.statusText), { status: r.status, holder: d.holder });
    this.lockTokens[id] = d.token; return d;
  }
  async lockBeat(id) {
    const r = await fetch(`/api/videos/${id}/lock`, { method: "PUT", headers: { "X-Lock-Token": this.lockTokens[id] ?? "" } });
    if (r.status === 401) toLogin();
    if (!r.ok) { const d = await r.json().catch(() => ({})); throw Object.assign(new Error(d.detail ?? r.statusText), { status: r.status, holder: d.holder }); }
  }
  lockRelease(id) {                                    // keepalive: still sent while the tab is closing
    const t = this.lockTokens[id]; delete this.lockTokens[id];
    if (t) fetch(`/api/videos/${id}/lock`, { method: "DELETE", headers: { "X-Lock-Token": t }, keepalive: true }).catch(() => {});
  }
  lockForce(id) { return this.#json(`/api/videos/${id}/lock/force`, { method: "POST" }); }
  /** Who am I? Sends the visitor to the login page when not signed in. */
  async start() {
    const s = await (await fetch("/api/session")).json();
    if (!s.authenticated) { toLogin(); return false; }
    this.me = s.user; return true;
  }
  get isAdmin() { return this.me?.role === "admin"; }
  async logout() { await fetch("/api/logout", { method: "POST" }); toLogin(); }
  changePassword(current, neu) { return this.#json("/api/session/password", { method: "POST", body: { current, new: neu } }); }
  users() { return this.#json("/api/admin/users"); }
  addUser(name, password, role) { return this.#json("/api/admin/users", { method: "POST", body: { name, password, role } }); }
  patchUser(id, patch) { return this.#json(`/api/admin/users/${id}`, { method: "PATCH", body: patch }); }
  deleteUser(id) { return this.#json(`/api/admin/users/${id}`, { method: "DELETE" }); }
  adminOverview() { return this.#json("/api/admin/overview"); }
  listVideos() { return this.#json("/api/videos"); }
  getVideo(id) { return this.#json(`/api/videos/${id}`); }
  renameVideo(id, name) { return this.#json(`/api/videos/${id}`, { method: "PATCH", body: { name } }); }
  deleteVideo(id) { return this.#json(`/api/videos/${id}`, { method: "DELETE" }); }
  getAnnotations(id) { return this.#json(`/api/videos/${id}/annotations`); }
  async saveAnnotations(id, boxes) {
    const r = await fetch(`/api/videos/${id}/annotations`, { method: "PUT", headers: { "Content-Type": "application/json", "X-Lock-Token": this.lockTokens[id] ?? "" }, body: JSON.stringify(boxes) });
    if (r.status === 401) toLogin();
    if (!r.ok) throw Object.assign(new Error(await detail(r)), { status: r.status });
    return r.json();
  }
  getLabels() { return this.#json("/api/labels"); }
  labelUsage() { return this.#json("/api/labels/usage"); }
  deleteLabel(name) { return this.#json("/api/labels/delete", { method: "POST", body: { name } }); }
  renameLabel(old, neu) { return this.#json("/api/labels/rename", { method: "POST", body: { old, new: neu } }); }
  saveLabels(labels) { return this.#json("/api/labels", { method: "PUT", body: labels }); }
  saveProgress(id, frame) { return this.#json(`/api/videos/${id}/progress`, { method: "PATCH", body: { frame } }); }
  activity(limit = 30) { return this.#json(`/api/activity?limit=${limit}`); }
  assistPrepare(id) { return this.#json(`/api/videos/${id}/assist/prepare`, { method: "POST" }); }
  assistPrepareStatus(id) { return this.#json(`/api/videos/${id}/assist/prepare`); }
  similarStart(id, body) { return this.#json(`/api/videos/${id}/similar`, { method: "POST", body }); }
  similarList(id) { return this.#json(`/api/videos/${id}/similar`); }
  similarResults(sid, threshold) { return this.#json(`/api/similar/${sid}${threshold == null ? "" : `?threshold=${threshold}`}`); }
  similarDelete(sid) { return this.#json(`/api/similar/${sid}`, { method: "DELETE" }); }
  similarFeedback(sid, start, verdict) { return this.#json(`/api/similar/${sid}/feedback`, { method: "POST", body: { start, verdict } }); }
  assistStatus() { return this.#json("/api/assist/status"); }
  /** Stream of boxes: first = clicked frame, then following frames. Throws on HTTP errors. */
  async *assistTrack(videoId, click, signal) {
    const r = await fetch(`/api/videos/${videoId}/assist/track`, { method: "POST", signal, headers: { "Content-Type": "application/json" }, body: JSON.stringify(click) });
    if (r.status === 401) toLogin();
    if (!r.ok) throw new Error(await detail(r));
    yield* readNdjson(r);
  }
  videoUrl(id) { return `/media/${id}/video.mp4`; }
  thumbUrl(id) { return `/media/${id}/thumb.jpg`; }
  exportUrl(id, fmt) { return `/api/videos/${id}/export.${fmt}`; }
  /** Streams the raw file (real progress, no multipart buffering). */
  upload(file, onProgress) {
    return new Promise((resolve, reject) => {
      const x = new XMLHttpRequest();
      x.open("POST", `/api/videos?name=${encodeURIComponent(file.name)}`);
      x.upload.onprogress = e => e.lengthComputable && onProgress?.(e.loaded / e.total);
      x.onload = () => { if (x.status === 401) toLogin(); x.status === 200 ? resolve(JSON.parse(x.responseText)) : reject(new Error(x.responseText)); };
      x.onerror = () => reject(new Error("network error"));
      x.send(file);
    });
  }
}
