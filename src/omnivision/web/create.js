// Analisador (arquivo local) e Estúdio (qualquer operação de criação).
import { h, api, enqueue, fill, head, panel, field, empty } from "./ui.js";
import { form } from "./forms.js";
import { watch } from "./jobs.js";
import { preview } from "./results.js";

const cache = {};
const group = name => (cache[name] ||= api(`/api/operations?group=${name}`).catch(e => { delete cache[name]; throw e; }));

const ANALYSES = [
  ["system", "get_metadata", "Ficha técnica (codec, resolução, trilhas)"], ["video", "detect_scenes", "Cenas, cortes e transições"],
  ["video", "analyze_camera_motion", "Movimento de câmera"], ["audio", "analyze_audio", "Áudio: silêncios, clipping, ruído"],
  ["audio", "analyze_loudness", "Loudness (LUFS e true peak)"], ["audio", "detect_speech", "Trechos com fala"],
  ["speech", "transcribe", "Transcrição"], ["text", "extract_text_timeline", "Texto na tela (OCR)"],
  ["music", "analyze_music", "Música: BPM, tom, estrutura"], ["vision", "detect_objects", "Objetos"],
  ["vision", "analyze_colors", "Cores"], ["vision", "analyze_visual_quality", "Qualidade visual"],
  ["social", "analyze_reel", "Vídeo curto: gancho, ritmo, legendas"], ["style", "analyze_editing_style", "Estilo de edição"],
  ["quality", "validate_media", "Validar arquivo"]];

export function analyzer(root, [preset]) {
  const path = h("input", { type: "text", id: "search", placeholder: "/home/você/Videos/arquivo.mp4", autocomplete: "off",
    value: preset ? decodeURIComponent(preset) : "" });
  const select = h("select", null, ANALYSES.map(([, op, text]) => h("option", { value: op }, text)));
  const options = h("div"), source = h("div"), live = h("div");
  const load = () => {
    const [g, op] = ANALYSES.find(a => a[1] === select.value);
    fill(options, () => group(g), data => {
      const spec = data.operations[op];
      return [spec.doc && h("p", { class: "muted" }, spec.doc), form(spec.params.filter(p => p.name !== "path"), "Analisar", async values => {
        if (!path.value.trim()) { path.focus(); throw new Error("Informe o caminho do arquivo."); }
        const file = path.value.trim();
        const { job_id } = await enqueue(op, { path: file, ...values });
        source.replaceChildren(file.startsWith("/") ? panel("Arquivo", preview(file)) : "");
        live.replaceChildren(panel("Resultado", watch(job_id)));
      })];
    });
  };
  select.addEventListener("change", load);
  root.append(head("Analisador", "Leitura de um arquivo local. Nada sai da máquina."),
    panel("Entrada", h("div", { class: "form" }, field("Caminho do arquivo", path), field("Análise", select)), options),
    live, source);
  load();
}

export function studio(root, [g, op]) {
  const picker = h("div"), work = h("div"), live = h("div");
  const names = { project: "Projetos", director: "Direção", style: "Estilo", edit: "Edição", quality: "Qualidade", memory: "Memória",
    library: "Acervo", social: "Social", semantic: "Semântica", video: "Vídeo", vision: "Visão", text: "Texto", audio: "Áudio",
    speech: "Fala", music: "Música", learning: "Aprendizado", system: "Sistema" };
  root.append(head("Estúdio", "Qualquer operação, com formulário gerado; a execução vai para a fila."), picker, work, live);
  fill(picker, () => api("/api/operations"), all => {
    const groups = Object.keys(all.groups).filter(x => x !== "jobs");
    const current = groups.includes(g) ? g : "project";
    const gs = h("select", null, groups.map(x => h("option", { value: x, selected: x === current }, names[x] || x)));
    const current_op = all.groups[current].includes(op) ? op : all.groups[current][0];
    const os = h("select", null, all.groups[current].map(x => h("option", { value: x, selected: x === current_op }, x)));
    gs.addEventListener("change", () => (location.hash = `#/estudio/${gs.value}`));
    os.addEventListener("change", () => (location.hash = `#/estudio/${current}/${os.value}`));
    fill(work, () => group(current), data => {
      const spec = data.operations[current_op];
      return panel(current_op, h("p", { class: "muted" }, spec.doc || "Sem descrição."), h("code", { class: "sig" }, spec.signature.split(") ")[0] + ")"),
        spec.params.length ? null : empty("Esta operação não tem parâmetros."),
        form(spec.params, "Enviar para a fila", async values => {
          const { job_id } = await enqueue(current_op, values);
          live.replaceChildren(panel("Execução", watch(job_id)));
          live.scrollIntoView({ block: "nearest" });
        }));
    });
    return panel(null, h("div", { class: "inline" }, field("Área", gs), field("Operação", os)));
  });
}
