// Navegação por hash e atalhos de teclado.
import { h, api, errorBox } from "./ui.js";
import { dashboard, projectsView, library, memoryView, tasks, settings } from "./views.js";
import { analyzer, studio } from "./create.js";

const SECTIONS = [["painel", "Painel", dashboard], ["projetos", "Projetos", projectsView], ["analisador", "Analisador", analyzer],
  ["estudio", "Estúdio", studio], ["biblioteca", "Biblioteca", library], ["memoria", "Memória", memoryView],
  ["tarefas", "Tarefas", tasks], ["ajustes", "Ajustes", settings]];

const main = document.getElementById("main"), help = document.getElementById("help");
const nav = document.getElementById("nav");
nav.append(h("ul", null, SECTIONS.map(([id, name], i) => h("li", null,
  h("a", { href: `#/${id}`, "data-id": id }, h("kbd", { "aria-hidden": "true" }, String(i + 1)), name)))));

function route() {
  const [id, ...args] = location.hash.replace(/^#\/?/, "").split("/");
  if (id === "main") return main.focus();
  const [key, name, view] = SECTIONS.find(s => s[0] === id) || SECTIONS[0];
  for (const a of nav.querySelectorAll("a")) a.toggleAttribute("aria-current", a.dataset.id === key);
  nav.querySelector("[aria-current]")?.setAttribute("aria-current", "page");
  nav.querySelector("[aria-current]")?.scrollIntoView({ block: "nearest", inline: "nearest" });
  document.title = `${name} · OmniVision`;
  for (const d of document.querySelectorAll("dialog[open]")) d.close();
  const root = h("div", { class: "view" });
  main.replaceChildren(root);
  try { view(root, args); } catch (e) { root.append(errorBox(e)); }
  window.scrollTo(0, 0);
}

document.getElementById("help-btn").addEventListener("click", () => help.showModal());
document.addEventListener("keydown", e => {
  if (e.ctrlKey || e.metaKey || e.altKey || document.querySelector("dialog[open]")) return; // Esc fecha o <dialog> nativamente
  const typing = e.target.matches("input:not([type=checkbox]), textarea, select");
  if (e.key === "Escape" && typing) return e.target.blur();
  if (typing) return;
  if (e.key >= "1" && e.key <= "8") location.hash = `#/${SECTIONS[e.key - 1][0]}`;
  else if (e.key === "?") help.showModal();
  else if (e.key === "/") {
    e.preventDefault();
    if (!document.getElementById("search")) { location.hash = "#/biblioteca"; setTimeout(() => document.getElementById("search")?.focus()); }
    else document.getElementById("search").focus();
  }
});
window.addEventListener("hashchange", route);
api("/api/session").then(s => (document.getElementById("version").textContent = s.version)).catch(() => {});
route();
