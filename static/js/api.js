/** All HTTP knowledge lives here; the rest of the app talks to this class. */
export class ApiClient {
  async #json(url, { method = "GET", body } = {}) {
    const r = await fetch(url, body === undefined ? { method } : { method, headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
    if (!r.ok) throw new Error((await r.text()) || r.statusText);
    return r.json();
  }
  listVideos() { return this.#json("/api/videos"); }
  getVideo(id) { return this.#json(`/api/videos/${id}`); }
  renameVideo(id, name) { return this.#json(`/api/videos/${id}`, { method: "PATCH", body: { name } }); }
  deleteVideo(id) { return this.#json(`/api/videos/${id}`, { method: "DELETE" }); }
  getAnnotations(id) { return this.#json(`/api/videos/${id}/annotations`); }
  saveAnnotations(id, boxes) { return this.#json(`/api/videos/${id}/annotations`, { method: "PUT", body: boxes }); }
  getLabels() { return this.#json("/api/labels"); }
  labelUsage() { return this.#json("/api/labels/usage"); }
  deleteLabel(name) { return this.#json("/api/labels/delete", { method: "POST", body: { name } }); }
  renameLabel(old, neu) { return this.#json("/api/labels/rename", { method: "POST", body: { old, new: neu } }); }
  saveLabels(labels) { return this.#json("/api/labels", { method: "PUT", body: labels }); }
  saveProgress(id, frame) { return this.#json(`/api/videos/${id}/progress`, { method: "PATCH", body: { frame } }); }
  activity(limit = 30) { return this.#json(`/api/activity?limit=${limit}`); }
  videoUrl(id) { return `/media/${id}/video.mp4`; }
  thumbUrl(id) { return `/media/${id}/thumb.jpg`; }
  exportUrl(id, fmt) { return `/api/videos/${id}/export.${fmt}`; }
  /** Streams the raw file (real progress, no multipart buffering). */
  upload(file, onProgress) {
    return new Promise((resolve, reject) => {
      const x = new XMLHttpRequest();
      x.open("POST", `/api/videos?name=${encodeURIComponent(file.name)}`);
      x.upload.onprogress = e => e.lengthComputable && onProgress?.(e.loaded / e.total);
      x.onload = () => x.status === 200 ? resolve(JSON.parse(x.responseText)) : reject(new Error(x.responseText));
      x.onerror = () => reject(new Error("network error"));
      x.send(file);
    });
  }
}
