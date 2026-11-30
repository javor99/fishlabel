import { ApiClient } from "./api.js";
import { LibraryView } from "./views/LibraryView.js";
import { AnnotatorView } from "./views/AnnotatorView.js";
import { Ocean } from "./ui/Ocean.js";

/** Hash router: "#/" -> library, "#/v/<id>" -> annotator. */
class Router {
  current = null;
  constructor(root, api, modal, ocean) { this.root = root; this.api = api; this.modal = modal; this.ocean = ocean; window.addEventListener("hashchange", () => this.go()); this.go(); }
  go() {
    this.current?.unmount(); this.modal.classList.add("hidden"); this.modal.onclick = null;
    const m = location.hash.match(/^#\/v\/(\w+)/);
    if (m) { this.ocean.stop(); this.current = new AnnotatorView(this.root, this.api, m[1], this.modal); }
    else { this.ocean.start(); this.current = new LibraryView(this.root, this.api, this.modal); scrollTo(0, 0); }
    this.current.mount();
  }
}
const api = new ApiClient();
if (await api.start()) new Router(document.getElementById("app"), api, document.getElementById("modal"), new Ocean(document.getElementById("ocean")));
