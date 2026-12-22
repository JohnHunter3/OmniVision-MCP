// Utilitários de DOM e API. Todo conteúdo entra por nós de texto (nunca innerHTML).
export function h(tag, attrs, ...children) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v === undefined || v === null || v === false) continue;
    if (k.startsWith("on")) el.addEventListener(k.slice(2), v);
    else if (k === "class") el.className = v;
    else if (["value", "checked", "selected"].includes(k)) el[k] = v;
    else el.setAttribute(k, v === true ? "" : v);
  }
  el.append(...children.flat(Infinity).filter(c => c !== undefined && c !== null && c !== false));
  return el;
}

let csrf = "";
export async function api(path, body) {
  const opts = { credentials: "same-origin" };
  if (body !== undefined) {
    if (!csrf) csrf = (await api("/api/session")).csrf;
    Object.assign(opts, { method: "POST", body: JSON.stringify(body),
      headers: { "Content-Type": "application/json", "X-OmniVision-CSRF": csrf } });
  }
  let r;
  try { r = await fetch(path, opts); }
  catch { throw new Error("Sem resposta do painel. Ele ainda está em execução?"); }
  const data = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(data.error || `Falha ${r.status}`);
  return data;
}
export const run = async (operation, params = {}, extra = {}) => (await api("/api/run", { operation, params, ...extra })).result;
export const enqueue = (operation, params = {}) => api("/api/jobs", { operation, params });

export const mediaUrl = (path, download) => `/api/media?path=${encodeURIComponent(path)}${download ? "&download=1" : ""}`;
export const thumbUrl = (path, t = 0) => `/api/thumb?path=${encodeURIComponent(path)}&t=${t}`;
export const baseName = p => String(p).split("/").pop();

let toastTimer;
export function toast(message, bad) {
  const box = document.getElementById("toast");
  box.textContent = message;
  box.className = bad ? "show bad" : "show";
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => (box.className = ""), bad ? 7000 : 3500);
}

export const empty = (text, ...extra) => h("p", { class: "empty" }, text, ...extra);
export const errorBox = e => h("div", { class: "error", role: "alert" }, h("strong", null, "Não deu certo. "), e.message || String(e));
export const panel = (title, ...body) => h("section", { class: "panel" }, title && h("h2", null, title), h("div", { class: "body" }, body));
export const head = (title, sub, ...actions) => h("div", { class: "head" },
  h("div", null, h("h1", null, title), sub && h("p", null, sub)), h("div", { class: "actions" }, actions));
export const field = (label, control, hint) => h("label", { class: "field" }, h("span", null, label), control, hint && h("small", null, hint));
export const badge = status => h("span", { class: `badge s-${status}` }, STATUS[status] || status);
export const STATUS = { queued: "na fila", running: "executando", done: "concluída", failed: "falhou", cancelled: "cancelada",
  blocked: "bloqueada", interrupted: "interrompida", working: "testado", available: "instalado", partial: "parcial",
  unavailable: "ausente", found: "instalado", ok: "ok", ausente: "ausente", alterada: "alterada" };

// Preenche `box` com o resultado de `load`, mostrando carregando e erro.
export async function fill(box, load, render) {
  box.replaceChildren(h("p", { class: "loading" }, "Carregando…"));
  try { box.replaceChildren(...[render(await load())].flat(Infinity).filter(Boolean)); }
  catch (e) { box.replaceChildren(errorBox(e)); }
}
export function lazy(load, render) {
  const box = h("div", { "aria-live": "polite" });
  fill(box, load, render);
  return box;
}

// Botão que executa uma ação assíncrona, sem cliques repetidos e com erro visível.
export function action(label, fn, cls = "") {
  const b = h("button", { type: "button", class: cls, onclick: async () => {
    b.disabled = true;
    try { await fn(); } catch (e) { toast(e.message, true); }
    b.disabled = false;
  } }, label);
  return b;
}

export function table(columns, rows, caption) {
  return h("div", { class: "scroll", tabindex: "0", role: "region", "aria-label": caption || "Tabela" },
    h("table", null, h("thead", null, h("tr", null, columns.map(c => h("th", { scope: "col" }, c)))),
      h("tbody", null, rows.map(r => h("tr", null, r.map(c => h("td", null, c)))))));
}

export function meter(label, percent, text) {
  const bar = h("i");
  const p = Math.max(0, Math.min(100, Number(percent) || 0));
  bar.style.width = `${p}%`;
  return h("div", { class: "meter" }, h("span", null, label), h("b", null, text),
    h("div", { class: p > 85 ? "track hot" : "track", role: "meter", "aria-label": label, "aria-valuemin": "0", "aria-valuemax": "100",
      "aria-valuenow": Math.round(p) }, bar));
}
