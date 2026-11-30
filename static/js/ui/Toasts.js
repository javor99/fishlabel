/** Tiny toast notifications. Toasts.show("Saved", { kind: "ok" | "err" | "info" }) */
export const Toasts = {
  show(msg, { kind = "info", ms = 3800 } = {}) {
    const host = document.getElementById("toasts"); if (!host) return;
    const el = document.createElement("div");
    el.className = `toast ${kind}`;
    el.innerHTML = `<span class="ti">${kind === "ok" ? "✓" : kind === "err" ? "⚠" : "✦"}</span><span></span>`;
    el.lastChild.textContent = msg;
    host.appendChild(el);
    const close = () => { el.classList.add("out"); setTimeout(() => el.remove(), 300); };
    el.onclick = close; setTimeout(close, ms);
  },
};
