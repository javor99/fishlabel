export function ago(ts) {
  const s = Math.max(0, Date.now() / 1000 - ts);
  if (s < 45) return "just now";
  if (s < 3600) return `${Math.round(s / 60)} min ago`;
  if (s < 86400) return `${Math.round(s / 3600)} h ago`;
  if (s < 86400 * 7) return `${Math.round(s / 86400)} d ago`;
  return new Date(ts * 1000).toLocaleDateString(undefined, { month: "short", day: "numeric" });
}
export const dur = s => { const m = Math.floor(s / 60), r = Math.round(s % 60); return s >= 3600 ? `${Math.floor(s / 3600)}:${String(Math.floor(s % 3600 / 60)).padStart(2, "0")}:${String(r).padStart(2, "0")}` : `${m}:${String(r).padStart(2, "0")}`; };
export function countUp(el, to, ms = 900) {
  if (matchMedia("(prefers-reduced-motion: reduce)").matches || to < 2) { el.textContent = to.toLocaleString(); return; }
  const t0 = performance.now();
  const f = t => { const p = Math.min(1, (t - t0) / ms), e = 1 - Math.pow(1 - p, 3); el.textContent = Math.round(to * e).toLocaleString(); if (p < 1) requestAnimationFrame(f); };
  requestAnimationFrame(f);
}
export function debounce(fn, ms) { let t; const d = (...a) => { clearTimeout(t); t = setTimeout(() => fn(...a), ms); }; d.flush = (...a) => { clearTimeout(t); fn(...a); }; d.cancel = () => clearTimeout(t); return d; }

/** Screen time as people say it: "0.4 s", "8.4 s", "42 s", "1 min 12 s", "1 h 04 min". Never a frame count. */
export function fmtSpan(s) {
  if (s == null || !isFinite(s)) return "–";
  if (s < 0.05) return "0 s";
  if (s < 10) return `${s.toFixed(1)} s`;
  if (s < 59.5) return `${Math.round(s)} s`;
  const t = Math.round(s);                                            // whole seconds first, so carries can never print "60 min"
  if (t < 3600) { const m = Math.floor(t / 60), r = t % 60; return r ? `${m} min ${r} s` : `${m} min`; }
  let h = Math.floor(t / 3600), m = Math.round((t % 3600) / 60);
  if (m === 60) { h++; m = 0; }
  return `${h} h ${String(m).padStart(2, "0")} min`;
}
/** Clock position: "0:48", "12:05", "1:02:03". */
export function fmtClock(s) {
  s = Math.max(0, Math.round(s)); const h = Math.floor(s / 3600), m = Math.floor(s % 3600 / 60), r = s % 60;
  return h ? `${h}:${String(m).padStart(2, "0")}:${String(r).padStart(2, "0")}` : `${m}:${String(r).padStart(2, "0")}`;
}
