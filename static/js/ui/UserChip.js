/** "Who am I" chip with a small menu: change password, (admins) manage the team, sign out. */
import { TeamDialog, PasswordDialog } from "./TeamDialog.js";

const esc = s => String(s).replace(/[&<>"]/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]);

export class UserChip {
  constructor(host, api, modal) { this.host = host; this.api = api; this.modal = modal; }
  mount() {
    const me = this.api.me, admin = this.api.isAdmin;
    this.host.innerHTML = `<div class="menu uchip"><button class="ghost" id="uc-btn" title="Signed in as ${esc(me.name)}">
        <span class="av">${esc(me.name.trim()[0]?.toUpperCase() ?? "?")}</span><span class="un">${esc(me.name)}</span>${admin ? '<span class="role">admin</span>' : ""}</button>
      <div class="pop">${admin ? '<button data-a="team">Team &amp; sessions<small>accounts, passwords, who is online</small></button>' : ""}
        <button data-a="pw">Change my password</button><button data-a="out">Sign out</button></div></div>`;
    const menu = this.host.querySelector(".menu");
    this.host.querySelector("#uc-btn").onclick = e => { e.stopPropagation(); menu.classList.toggle("open"); };
    document.addEventListener("click", () => menu.classList.remove("open"));
    this.host.querySelector("[data-a=out]").onclick = () => this.api.logout();
    this.host.querySelector("[data-a=pw]").onclick = () => new PasswordDialog(this.modal, this.api).open();
    this.host.querySelector("[data-a=team]")?.addEventListener("click", () => new TeamDialog(this.modal, this.api).open());
  }
}
