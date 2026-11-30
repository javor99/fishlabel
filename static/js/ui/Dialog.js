/**
 * Our own confirm / prompt dialogs (instead of the browser's grey pop-ups). Both return Promises:
 *   await Dialog.confirm({ title, message, items, confirmLabel, cancelLabel, danger })  -> true | false
 *   await Dialog.prompt({ title, label, value, confirmLabel, type })                     -> string | null
 * `items` is an optional list of { color, name, detail } shown under the message (used for "what will be deleted").
 * Esc / click outside cancels; Enter confirms; for dangerous actions the focus starts on Cancel so a stray Enter is safe.
 */
const esc = s => String(s ?? "").replace(/[&<>"]/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]);

function open({ icon, title, message, items = [], input = null, confirmLabel = "OK", cancelLabel = "Cancel", danger = false }) {
  return new Promise(resolve => {
    const previous = document.activeElement;
    const wrap = document.createElement("div");
    wrap.className = "dlgwrap";
    wrap.innerHTML = `<div class="dlgcard${danger ? " danger" : ""}" role="alertdialog" aria-modal="true" aria-labelledby="dlg-t">
      <div class="dlghead"><span class="dlgico">${icon}</span><h3 id="dlg-t">${esc(title)}</h3></div>
      ${message ? `<div class="dlgmsg">${String(message).split(/\n{2,}/).map(p => `<p>${esc(p)}</p>`).join("")}</div>` : ""}
      ${items.length ? `<ul class="dlgitems">${items.map(i => `<li>${i.color ? `<span class="sw" style="background:${esc(i.color)}"></span>` : ""}<b>${esc(i.name)}</b>${i.detail ? `<span>${esc(i.detail)}</span>` : ""}</li>`).join("")}</ul>` : ""}
      ${input ? `<label class="dlgfield">${esc(input.label || "")}<input id="dlg-in" type="${input.type || "text"}" value="${esc(input.value || "")}" placeholder="${esc(input.placeholder || "")}" autocomplete="off" maxlength="200"></label>` : ""}
      <div class="dlgbtns"><button type="button" class="dcancel">${esc(cancelLabel)}</button><button type="button" class="dok ${danger ? "dangerbtn" : "primary"}">${esc(confirmLabel)}</button></div></div>`;
    document.body.appendChild(wrap);
    const card = wrap.firstElementChild, ok = card.querySelector(".dok"), cancel = card.querySelector(".dcancel"), field = card.querySelector("#dlg-in");
    let done = false;
    const finish = value => {
      if (done) return; done = true;
      card.classList.add("leaving"); wrap.classList.add("leaving");
      setTimeout(() => wrap.remove(), 140);
      try { previous?.focus?.(); } catch { /* element is gone */ }
      resolve(value);
    };
    const accept = () => finish(field ? (field.value.trim() || null) : true);
    const sync = () => { if (field) ok.disabled = !field.value.trim(); };
    ok.onclick = accept; cancel.onclick = () => finish(field ? null : false);
    wrap.addEventListener("mousedown", e => { if (e.target === wrap) cancel.click(); });
    wrap.addEventListener("keydown", e => {
      e.stopPropagation();                                              // editor shortcuts must not fire while a dialog is open
      if (e.key === "Escape") { e.preventDefault(); cancel.click(); }
      else if (e.key === "Enter" && !(e.target === cancel)) { e.preventDefault(); if (!ok.disabled) accept(); }
      else if (e.key === "Tab") {                                       // keep focus inside the card
        const f = [...card.querySelectorAll("input,button:not(:disabled)")], i = f.indexOf(document.activeElement);
        e.preventDefault(); f[(i + (e.shiftKey ? -1 : 1) + f.length) % f.length].focus();
      }
    });
    wrap.addEventListener("keyup", e => e.stopPropagation());
    if (field) { field.oninput = sync; sync(); field.focus(); field.select(); } else (danger ? cancel : ok).focus();
  });
}

export const Dialog = {
  confirm: ({ title = "Are you sure?", message = "", items = [], confirmLabel = "OK", cancelLabel = "Cancel", danger = false } = {}) =>
    open({ icon: danger ? "🗑" : "❔", title, message, items, confirmLabel, cancelLabel, danger }),
  prompt: ({ title = "", label = "", value = "", placeholder = "", confirmLabel = "Save", type = "text" } = {}) =>
    open({ icon: "✎", title, input: { label, value, placeholder, type }, confirmLabel }),
};
