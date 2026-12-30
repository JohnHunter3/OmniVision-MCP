// Apresentação de resultados: números, linha do tempo, tabelas e prévias; o JSON fica recolhido.
import { h, mediaUrl, baseName, table, empty } from "./ui.js";

const KIND = [[/\.(mp4|mov|mkv|webm|m4v|ogv)$/i, "video"], [/\.(wav|mp3|flac|m4a|aac|ogg|opus)$/i, "audio"],
  [/\.(png|jpe?g|webp|gif|bmp)$/i, "img"]];
const FILE = /^\/.+\.[a-z0-9]{2,8}$/i;
const START = ["t", "start", "time", "time_s", "at", "start_s"];

export function preview(path, name = baseName(path)) {
  const kind = KIND.find(([re]) => re.test(path))?.[1];
  const src = mediaUrl(path);
  const el = kind === "img" ? h("img", { src, alt: baseName(path), loading: "lazy" })
    : kind ? h(kind, { src, controls: true, preload: "metadata", "aria-label": baseName(path) }) : null;
  return h("figure", { class: "preview" }, el, h("figcaption", null, h("span", { class: "path", title: path }, name),
    h("a", { href: mediaUrl(path, true), download: baseName(path) }, "Baixar")));
}

export const timecode = s => {
  const v = Math.max(0, Number(s) || 0), m = Math.floor(v / 60);
  return `${String(m).padStart(2, "0")}:${(v % 60).toFixed(2).padStart(5, "0")}`;
};

const isObj = v => v && typeof v === "object" && !Array.isArray(v);
const scalar = v => v === null || ["string", "number", "boolean"].includes(typeof v);
const fmt = v => typeof v === "number" ? (Number.isInteger(v) ? String(v) : String(Math.round(v * 1000) / 1000))
  : typeof v === "boolean" ? (v ? "sim" : "não") : v === null || v === undefined ? "—" : String(v);
const cell = v => scalar(v) ? fmt(v) : Array.isArray(v) && v.every(scalar) ? v.slice(0, 12).map(fmt).join(", ")
  : h("code", null, JSON.stringify(v).slice(0, 120));
const label = k => k.replaceAll("_", " ");
const timeKey = row => START.find(k => typeof row?.[k] === "number");

function lanes(found) {
  const all = found.flatMap(([, rows]) => rows.map(r => Math.max(r[timeKey(r)], r.end ?? 0)));
  const max = Math.max(...all, 0.001);
  return h("div", { class: "timeline", role: "group", "aria-label": "Linha do tempo" },
    found.map(([name, rows], i) => h("div", { class: "lane" }, h("span", null, label(name)),
      h("div", { class: `strip c${i % 5}` }, rows.slice(0, 600).map(r => {
        const a = r[timeKey(r)], b = typeof r.end === "number" ? r.end : a;
        const mark = h("i", { title: `${timecode(a)}${b > a ? " – " + timecode(b) : ""} ${r.text ?? r.type ?? r.label ?? r.motion ?? ""}` });
        mark.style.left = `${(a / max) * 100}%`;
        mark.style.width = `${Math.max(((b - a) / max) * 100, 0.3)}%`;
        return mark;
      })))),
    h("div", { class: "axis" }, h("span", null, "00:00.00"), h("span", null, timecode(max / 2)), h("span", null, timecode(max))));
}

function spark(values) {
  const NS = "http://www.w3.org/2000/svg", svg = document.createElementNS(NS, "svg");
  const lo = Math.min(...values), hi = Math.max(...values), span = hi - lo || 1, step = Math.max(1, Math.floor(values.length / 400));
  const pts = values.filter((_, i) => i % step === 0);
  const line = document.createElementNS(NS, "polyline");
  line.setAttribute("points", pts.map((v, i) => `${(i / (pts.length - 1)) * 400},${56 - ((v - lo) / span) * 52}`).join(" "));
  svg.setAttribute("viewBox", "0 0 400 60");
  svg.setAttribute("preserveAspectRatio", "none");
  svg.setAttribute("role", "img");
  svg.setAttribute("aria-label", `${values.length} valores, de ${fmt(lo)} a ${fmt(hi)}`);
  svg.append(line);
  return h("div", { class: "spark" }, svg, h("small", null, `${values.length} amostras · mín. ${fmt(lo)} · máx. ${fmt(hi)}`));
}

function section(data, depth) {
  if (typeof data === "string") return FILE.test(data) ? preview(data) : h("p", { class: "text" }, data);
  if (scalar(data)) return h("p", { class: "text" }, fmt(data));
  if (Array.isArray(data)) {
    if (!data.length) return empty("Nenhum item.");
    if (data.every(v => typeof v === "number") && data.length > 12) return spark(data);
    // série [tempo, valor]
    if (data.length > 12 && data.every(v => Array.isArray(v) && v.length === 2 && v.every(n => typeof n === "number")))
      return spark(data.map(v => v[1]));
    if (data.every(scalar)) return data.every(v => typeof v === "string" && FILE.test(v)) ? data.slice(0, 12).map(v => preview(v))
      : h("ul", { class: "chips" }, data.slice(0, 200).map(v => h("li", null, fmt(v))));
    const cols = [...new Set(data.slice(0, 50).flatMap(r => isObj(r) ? Object.keys(r) : ["valor"]))].slice(0, 9);
    const rows = data.slice(0, 100).map(r => cols.map(c => {
      const v = isObj(r) ? r[c] : r;
      if (START.concat("end").includes(c) && typeof v === "number") return timecode(v);
      return typeof v === "string" && FILE.test(v) ? h("a", { href: mediaUrl(v, true), title: v }, baseName(v)) : cell(v);
    }));
    return [table(cols.map(label), rows), data.length > 100 && h("small", null, `Mostrando 100 de ${data.length}.`)];
  }
  const entries = Object.entries(data);
  if (!entries.length) return empty("Resultado vazio.");
  const facts = entries.filter(([, v]) => scalar(v) && !(typeof v === "string" && (FILE.test(v) || v.length > 60)));
  const rest = entries.filter(e => !facts.includes(e));
  const timed = rest.filter(([, v]) => Array.isArray(v) && v.length && v.every(r => isObj(r) && timeKey(r)));
  return [
    facts.length > 0 && h("dl", { class: "facts" }, facts.map(([k, v]) => h("div", null, h("dt", null, label(k)), h("dd", null, fmt(v))))),
    timed.length > 0 && lanes(timed),
    rest.map(([k, v]) => v === null || (Array.isArray(v) && !v.length) || (isObj(v) && !Object.keys(v).length) ? null
      : depth > 2 ? h("details", null, h("summary", null, label(k)), h("pre", null, JSON.stringify(v, null, 1).slice(0, 20000)))
      : h("div", { class: "group" }, h("h3", null, label(k)), section(v, depth + 1))),
  ];
}

export function result(data) {
  return h("div", { class: "result" }, section(data, 0),
    h("details", null, h("summary", null, "JSON completo"), h("pre", { tabindex: "0" }, JSON.stringify(data, null, 1).slice(0, 200000))));
}
