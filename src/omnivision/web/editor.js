// Jornada local: momento encontrado → trecho → projeto → correção de cortes e legendas.
import { h, api, run, enqueue, fill, panel, field, action, empty, errorBox, toast, mediaUrl, baseName } from "./ui.js";
import { watch } from "./jobs.js";
import { timecode } from "./results.js";

const number = (value, step = "0.01") => h("input", { type: "number", min: "0", step, value: String(value), required: true });

// Player limitado ao trecho (#t=início,fim), com tempo exato e passo de um quadro.
function segment(path, start, end, fps = 30) {
  const video = h("video", { controls: true, preload: "metadata", "aria-label": `Trecho de ${baseName(path)}` });
  const clock = h("output", { class: "path", "aria-label": "Tempo atual na fonte" }, timecode(start));
  const box = h("div", { class: "segment" });
  // Os tempos vêm de campos da página: só números entram na URL.
  const show = (a, b) => {
    const from = Number(a) || 0, to = Number(b) || 0;
    video.src = `${mediaUrl(path)}#t=${from}${to > from ? `,${to}` : ""}`;
  };
  const nudge = frames => { video.pause(); video.currentTime = Math.max(0, video.currentTime + frames / fps); };
  video.addEventListener("timeupdate", () => (clock.textContent = timecode(video.currentTime)));
  video.addEventListener("error", () => box.replaceChildren(errorBox(new Error(
    `Não foi possível tocar ${baseName(path)}: fonte ausente, fora das pastas permitidas ou formato que o navegador não lê.`))));
  show(start, end);
  box.append(video, h("div", { class: "actions start" }, action("Quadro anterior", () => nudge(-1)),
    action("Próximo quadro", () => nudge(1)), clock));
  return { box, show };
}

export function momentSearch() {
  const results = h("div", { "aria-live": "polite" }), live = h("div");
  const query = h("input", { type: "search", placeholder: "ex.: preço, placa vermelha" });
  const folder = h("input", { type: "text", placeholder: "/caminho/da/pasta", autocomplete: "off" });
  const moment = item => {
    const player = h("div");
    const open = e => {
      const start = number(e.time_s ?? 0), end = number(e.end_s ?? (e.time_s ?? 0) + 10);
      const name = h("input", { type: "text", value: baseName(item.path).replace(/\.[^.]+$/, ""), required: true });
      const view = segment(item.path, start.value, end.value);
      player.replaceChildren(view.box, h("form", { class: "inline", onsubmit: async ev => {
        ev.preventDefault();
        try {
          const r = await api("/api/clip", { name: name.value, path: item.path, start: Number(start.value), end: Number(end.value) });
          location.hash = `#/projetos/${encodeURIComponent(r.project)}`;
        } catch (err) { toast(err.message, true); }
      } }, field("Entrada (s)", start), field("Saída (s)", end),
        action("Assistir trecho", () => view.show(start.value, end.value)),
        field("Nome do projeto", name), h("button", { class: "primary" }, "Criar projeto com o trecho")));
    };
    return h("li", null, h("strong", { class: "path", title: item.path }, baseName(item.path)),
      h("small", { class: "muted" }, ` correspondência: ${item.match}${item.missing ? ` (faltou: ${item.missing.join(", ")})` : ""}`),
      h("ul", { class: "list" }, item.evidence.map(e => h("li", null,
        h("span", null, `${e.time_s === undefined ? "sem tempo" : timecode(e.time_s)} · ${e.modality}: ${e.text}`),
        item.kind === "video" && action("Abrir trecho", () => open(e))))),
      player);
  };
  const search = () => fill(results, () => run("search_content", { query: query.value.trim(), page_size: 10 }), r => [
    r.items.length ? [h("p", { class: "muted" }, `${r.items.length} de ${r.total} arquivos`), h("ul", { class: "moments" }, r.items.map(moment))]
      : empty("Nenhum momento encontrado. Fala e texto na tela só aparecem depois de indexados."),
    r.hint && h("p", { class: "muted" }, r.hint)]);
  return panel("Buscar momento",
    h("form", { class: "inline", role: "search", onsubmit: e => { e.preventDefault(); search(); } },
      field("O que aparece ou é dito", query), h("button", { class: "primary" }, "Buscar momento")),
    h("form", { class: "inline", onsubmit: async e => {
      e.preventDefault();
      if (!folder.value.trim()) return toast("Informe a pasta.", true);
      try {
        const { job_id } = await enqueue("index_content", { folder: folder.value.trim(), extract: ["fala", "texto"] });
        live.replaceChildren(watch(job_id));
      } catch (err) { toast(err.message, true); }
    } }, field("Pasta já indexada", folder, "Analisa fala e texto na tela nesta máquina; pode demorar."),
      h("button", null, "Indexar fala e texto")),
    live, results);
}

export function editor(project, version, reload) {
  const box = h("div", { class: "editor" });
  fill(box, () => run("load_timeline", { project, version }), tl => {
    const player = h("div"), problem = h("div");
    const clips = tl.video.map((c, i) => {
      if (c.src.startsWith("color:")) return null;
      const start = number(c.in, "any"), end = number(c.out, "any");
      return { i, c, start, end, row: h("fieldset", null, h("legend", null, `Clipe ${i + 1} · ${baseName(c.src)}`),
        h("div", { class: "inline" }, field("Entrada (s)", start), field("Saída (s)", end),
          action("Assistir trecho", () => player.replaceChildren(segment(c.src, start.value, end.value, tl.fps).box)))) };
    }).filter(Boolean);
    const words = tl.captions.words.map(w => ({ w, input: h("input", { type: "text", value: w.w }) }));
    const text = h("input", { type: "text" }), from = number(0), to = number(2);
    const save = async () => {
      problem.replaceChildren();
      const body = {
        base_version: version,
        clips: clips.filter(x => Number(x.start.value) !== x.c.in || Number(x.end.value) !== x.c.out)
          .map(x => ({ index: x.i, in: Number(x.start.value), out: Number(x.end.value) })),
        words: Object.fromEntries(words.flatMap((x, i) => x.input.value !== x.w.w ? [[i, x.input.value]] : [])),
        add: text.value.trim() ? { text: text.value, start: Number(from.value), end: Number(to.value) } : null,
      };
      if (!body.clips.length && !Object.keys(body.words).length && !body.add) return toast("Nada para salvar.");
      try {
        const r = await api(`/api/projects/${encodeURIComponent(project)}/correct`, body);
        toast(`Salvo como v${r.version}. A versão anterior continua disponível.`);
        await reload();
      } catch (e) { problem.replaceChildren(errorBox(e), action("Recarregar projeto", reload)); }
    };
    return [
      clips.map(x => x.row), player,
      h("h3", null, "Legendas"),
      words.length ? h("div", { class: "words" }, words.map(x => field(timecode(x.w.start), x.input)))
        : empty("Sem legendas nesta versão."),
      h("div", { class: "inline" }, field("Nova legenda", text), field("Início na montagem (s)", from), field("Fim (s)", to)),
      h("p", { class: "muted" }, "Apagar o texto remove a palavra. Trechos acrescentados ao corte não ganham legenda sozinhos."),
      problem, h("div", { class: "actions start" }, action("Salvar correção", save, "primary")),
    ];
  });
  return box;
}
