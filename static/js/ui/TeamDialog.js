import { Dialog as Ask } from "./Dialog.js";          // (this file has its own base class called Dialog)

const esc = s => String(s ?? "").replace(/[&<>"]/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]);
const ago = t => { if (!t) return "never"; const s = Math.max(0, Date.now() / 1000 - t); return s < 90 ? "just now" : s < 5400 ? `${Math.round(s / 60)} min ago` : s < 129600 ? `${Math.round(s / 3600)} h ago` : `${Math.round(s / 86400)} d ago`; };

class Dialog {
  constructor(modal, api) { this.modal = modal; this.api = api; }
  show(html) {
    this.modal.innerHTML = `<div class="box dlg">${html}</div>`; this.modal.classList.remove("hidden");
    this.modal.onclick = e => { if (e.target === this.modal) this.close(); };
  }
  close() { this.modal.classList.add("hidden"); this.modal.onclick = null; }
  $(s) { return this.modal.querySelector(s); }
}

export class PasswordDialog extends Dialog {
  open() {
    this.show(`<h3>Change my password</h3><p class="dim">You'll be signed out everywhere and sign in again with the new password.</p>
      <input id="p-cur" type="password" placeholder="Current password" autocomplete="current-password">
      <input id="p-new" type="password" placeholder="New password (min 4 characters)" autocomplete="new-password">
      <p class="err" id="p-err"></p><div class="row"><button id="p-x" class="ghost">Cancel</button><button id="p-ok" class="primary">Change password</button></div>`);
    this.$("#p-x").onclick = () => this.close();
    this.$("#p-ok").onclick = async () => {
      try { await this.api.changePassword(this.$("#p-cur").value, this.$("#p-new").value); location.href = "/login"; }
      catch (e) { this.$("#p-err").textContent = e.message; }
    };
  }
}

/** Admin: accounts, password resets, enable/disable, who is signed in. */
export class TeamDialog extends Dialog {
  async open() { await this.render(); }
  async render(err = "") {
    const [users, ov] = await Promise.all([this.api.users(), this.api.adminOverview()]);
    const online = new Set(ov.sessions.map(s => s.user));
    this.show(`<h3>Team</h3>
      <table class="team"><tbody>${users.map(u => `<tr data-id="${u.id}" class="${u.active ? "" : "off"}">
        <td><b>${esc(u.name)}</b>${online.has(u.name) ? ' <span class="dotlive" title="signed in now"></span>' : ""}<small>${u.role}${u.active ? "" : " · disabled"} · last sign-in ${ago(u.last_login)}</small></td>
        <td class="acts"><button data-a="pw" class="ghost">New password</button>
          ${u.id === this.api.me.id ? "" : `<button data-a="tog" class="ghost">${u.active ? "Disable" : "Enable"}</button><button data-a="role" class="ghost">${u.role === "admin" ? "Make member" : "Make admin"}</button><button data-a="del" class="ghost danger">Delete</button>`}</td></tr>`).join("")}</tbody></table>
      <h4>Add an account</h4><div class="row"><input id="n-name" placeholder="Name"><input id="n-pw" type="text" placeholder="Password (unique)">
        <select id="n-role"><option value="member">member</option><option value="admin">admin</option></select><button id="n-add" class="primary">Add</button></div>
      <p class="err" id="t-err">${esc(err)}</p>
      <h4>Signed in now · ${ov.sessions.length} session${ov.sessions.length === 1 ? "" : "s"}</h4>
      <div class="sess">${ov.sessions.map(s => `<div><b>${esc(s.user)}</b> <span class="dim">${esc(s.ip)} · active ${ago(s.last_seen)}</span></div>`).join("") || '<span class="dim">nobody</span>'}</div>
      <div class="row"><button id="t-x" class="ghost">Close</button></div>`);
    this.$("#t-x").onclick = () => this.close();
    const run = async fn => { try { await fn(); await this.render(); } catch (e) { await this.render(e.message); } };
    this.$("#n-add").onclick = () => run(() => this.api.addUser(this.$("#n-name").value, this.$("#n-pw").value, this.$("#n-role").value));
    this.modal.querySelectorAll("tr[data-id]").forEach(tr => {
      const id = tr.dataset.id, u = users.find(x => x.id === id);
      tr.querySelector("[data-a=pw]").onclick = async () => { const p = await Ask.prompt({ title: `New password for ${u.name}`, label: "New password", confirmLabel: "Set password" }); if (p) run(() => this.api.patchUser(id, { password: p })); };
      tr.querySelector("[data-a=tog]")?.addEventListener("click", () => run(() => this.api.patchUser(id, { active: !u.active })));
      tr.querySelector("[data-a=role]")?.addEventListener("click", () => run(() => this.api.patchUser(id, { role: u.role === "admin" ? "member" : "admin" })));
      tr.querySelector("[data-a=del]")?.addEventListener("click", async () => { if (await Ask.confirm({ title: `Delete ${u.name}?`, danger: true, confirmLabel: "Delete account", message: "They won't be able to sign in any more. Their videos stay on the server." })) run(() => this.api.deleteUser(id)); });
    });
  }
}
