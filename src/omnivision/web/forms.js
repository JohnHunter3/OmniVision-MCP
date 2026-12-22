// Formulário gerado a partir dos parâmetros de uma operação (/api/operations).
import { h, field } from "./ui.js";

function widget(p) {
  const t = p.type, d = p.default;
  if (t === "kwargs")
    return { el: h("textarea", { rows: "3", placeholder: "{ … }", spellcheck: "false" }),
      read: e => e.value.trim() ? parse(e.value, p.name) : undefined, hint: "campos extras, em JSON (opcional)" };
  if (t.startsWith("bool") || typeof d === "boolean")
    return { el: h("input", { type: "checkbox", checked: d === true }), read: e => e.checked === (d === true) ? undefined : e.checked };
  const numeric = /^(int|float)/.test(t) || typeof d === "number";
  if (numeric && !t.includes("str"))
    return { el: h("input", { type: "number", step: "any", placeholder: d ?? "" }), read: e => e.value === "" ? undefined : Number(e.value) };
  if (t.startsWith("list[str]"))
    return { el: h("textarea", { rows: "3", placeholder: "um item por linha" }),
      read: e => { const v = e.value.split("\n").map(s => s.trim()).filter(Boolean); return v.length ? v : undefined; }, hint: "um por linha" };
  if (t.startsWith("list") || t.startsWith("dict"))
    return { el: h("textarea", { rows: "4", placeholder: t.startsWith("list") ? "[ … ]" : "{ … }", spellcheck: "false" }),
      read: e => e.value.trim() ? parse(e.value, p.name) : undefined, hint: "JSON" };
  return { el: h("input", { type: "text", placeholder: d === null || d === "" ? "" : String(d ?? ""), autocomplete: "off" }),
    read: e => {
      const v = e.value.trim();
      if (!v) return undefined;
      if ((t === "" || t === "Any" || t.includes("dict")) && /^[[{]|^-?\d+(\.\d+)?$|^(true|false)$/.test(v)) return parse(v, p.name);
      return v;
    } };
}
function parse(text, name) {
  try { return JSON.parse(text); }
  catch { throw new Error(`O campo “${name}” precisa ser um JSON válido.`); }
}

export function form(params, submitLabel, onSubmit, fixed = {}) {
  const inputs = params.filter(p => !(p.name in fixed)).map(p => ({ p, ...widget(p) }));
  const button = h("button", { type: "submit", class: "primary" }, submitLabel);
  const error = h("p", { class: "form-error", role: "alert" });
  return h("form", { class: "form", novalidate: true, onsubmit: async ev => {
    ev.preventDefault();
    error.textContent = "";
    button.disabled = true;
    try {
      const values = { ...fixed };
      for (const i of inputs) {
        const v = i.read(i.el);
        if (v !== undefined && i.p.type === "kwargs") Object.assign(values, v);
        else if (v !== undefined) values[i.p.name] = v;
        else if (i.p.required) {
          if (i.el.type === "checkbox") values[i.p.name] = false;
          else { i.el.focus(); throw new Error(`Preencha o campo obrigatório “${i.p.name}”.`); }
        }
      }
      await onSubmit(values);
    } catch (e) { error.textContent = e.message; }
    button.disabled = false;
  } },
    inputs.map(i => field(i.p.name + (i.p.required ? " *" : ""), i.el, i.hint)),
    error, h("div", null, button));
}
