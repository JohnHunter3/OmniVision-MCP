// Painel, Projetos, Biblioteca, Memória, Tarefas e Ajustes.
import { h, api, run, enqueue, fill, lazy, head, panel, field, badge, action, table, meter, empty, toast, thumbUrl, mediaUrl, baseName, STATUS } from "./ui.js";
import { result, preview } from "./results.js";
import { watch, progress, controls, isOpen } from "./jobs.js";
import { momentSearch, editor } from "./editor.js";

const gb = mb => `${(mb / 1024).toFixed(1)} GB`;
const degrees = t => t ? `${Math.round(t)} °C` : "sem sensor";
const projectLink = p => h("a", { href: `#/projetos/${encodeURIComponent(p.id)}` }, p.name || p.id);

export function confirmDialog(text) {
  return new Promise(resolve => {
    const d = h("dialog", { "aria-label": "Confirmação" }, h("p", null, text),
      h("form", { method: "dialog", class: "actions" }, h("button", { value: "no" }, "Voltar"), h("button", { value: "yes", class: "danger" }, "Confirmar")));
    d.addEventListener("close", () => { d.remove(); resolve(d.returnValue === "yes"); });
    document.body.append(d);
    d.showModal();
  });
}

export function jobTable(jobsList, refresh) {
  if (!jobsList.length) return empty("Nenhuma tarefa por aqui.");
  return table(["Situação", "Operação", "Progresso", "Tempo", ""], jobsList.map(j => [
    badge(j.status),
    h("a", { href: `#/tarefas/${encodeURIComponent(j.job_id)}` }, j.operation),
    h("div", null, progress(j), h("small", null, j.error || j.step || "")),
    j.elapsed_s !== undefined ? `${j.elapsed_s} s` : "—",
    controls(j, refresh)]), "Tarefas");
}

export function dashboard(root) {
  const box = h("div");
  root.append(head("Painel", "Estado da máquina, da fila e do estúdio.", action("Atualizar", () => load())), box);
  const load = () => fill(box, () => api("/api/status"), s => {
    const sys = s.system, gpu = sys.gpu;
    return [
      h("div", { class: "cols" },
        panel("Sistema",
          meter("CPU", sys.cpu.percent, `${sys.cpu.percent}% · ${sys.cpu.cores} núcleos · ${degrees(sys.cpu.temp_c)}`),
          meter("RAM", 100 - (100 * sys.ram.available_mb) / sys.ram.total_mb, `${gb(sys.ram.available_mb)} livres de ${gb(sys.ram.total_mb)}`),
          gpu.vram_total_mb ? meter("VRAM", 100 - (100 * gpu.vram_free_mb) / gpu.vram_total_mb, `${gb(gpu.vram_free_mb)} livres · ${degrees(gpu.temp_c)}`)
            : empty("Sem GPU NVIDIA disponível."),
          h("p", { class: "muted" }, `Disco livre: ${sys.disk.free_gb} GB · cache: ${sys.cache.size_mb} MB · modo: ${sys.mode.name}`),
          h("p", { class: "muted path" }, `Estúdio: ${s.studio_dir}`)),
        panel("Projetos recentes",
          s.projects.length ? h("ul", { class: "list" }, s.projects.map(p => h("li", null, projectLink(p),
            h("small", null, `v${p.timeline_version || 0} · ${(p.updated || "").replace("T", " ")}`))))
            : empty("Nenhum projeto ainda. ", h("a", { href: "#/estudio/project/create_project" }, "Criar o primeiro")),
          h("p", { class: "muted" }, `Acervo: ${s.library.files} arquivos (${s.library.size_gb} GB)`))),
      panel("Fila", jobTable(s.queue.jobs, load)),
      panel("Capacidades nesta máquina", h("div", { class: "caps" }, Object.entries(s.capabilities).map(([area, items]) =>
        h("div", null, h("h3", null, { analysis: "Análise", creation: "Criação", export: "Exportação", system: "Sistema" }[area] || area),
          h("ul", { class: "list" }, Object.entries(items).map(([name, v]) => h("li", null, h("span", null, name.replaceAll("_", " ")),
            badge(v.status || v), v.reason && h("small", null, v.reason)))))))),
    ];
  });
  load();
}

export function projectsView(root, [id]) {
  if (id) return projectDetail(root, decodeURIComponent(id));
  let archived = false;
  const box = h("div");
  const load = () => fill(box, () => api(`/api/projects${archived ? "?archived=1" : ""}`), ({ projects }) => projects.length
    ? panel(null, table(["Projeto", "Domínio", "Versão", "Atualizado"], projects.map(p => [
      archived ? p.name : projectLink(p), p.domain || "—", `v${p.timeline_version || 0}`, (p.updated || "").replace("T", " ")]), "Projetos"))
    : panel(null, empty(archived ? "Nada arquivado." : "Nenhum projeto ainda. Crie um no Estúdio.")));
  root.append(head("Projetos", "Timelines versionadas e entregas.",
    h("label", { class: "check" }, h("input", { type: "checkbox", onchange: e => { archived = e.target.checked; load(); } }), "Arquivados"),
    h("a", { class: "button primary", href: "#/estudio/project/create_project" }, "Novo projeto")), box);
  load();
}

function projectDetail(root, id) {
  const box = h("div"), live = h("div");
  const url = `/api/projects/${encodeURIComponent(id)}`;
  const queue = async (op, params, reload) => {
    const { job_id } = await enqueue(op, params);
    live.replaceChildren(panel("Tarefa em andamento", watch(job_id, () => reload && load())));
    live.scrollIntoView({ block: "nearest" });
  };
  const load = () => fill(box, () => api(url), p => {
    const abs = rel => `${p.path}/${rel}`;
    const formats = ["otio", "kdenlive", "mlt", "edl", "blender", "srt", "vtt", "ass"].map(f =>
      h("label", { class: "check" }, h("input", { type: "checkbox", value: f, checked: f === "otio" }), f));
    const videos = [...p.files.exports, ...p.files.previews].filter(f => /\.(mp4|webm|mov)$/i.test(f));
    const others = [...p.files.editable, ...p.files.reports];
    const hasTimeline = p.timeline_version > 0;
    return [
      head(p.name, `${p.domain || "sem domínio"} · versão atual v${p.timeline_version} · ${p.status}`,
        h("a", { class: "button", href: "#/projetos" }, "Voltar")),
      panel("Produção", hasTimeline ? [
        h("div", { class: "actions start" },
          action("Renderizar prévia", () => queue("render_preview", { project: p.id }, true), "primary"),
          action("Renderizar final", () => queue("render_final", { project: p.id }, true)),
          (p.files.exports.length > 0 || p.files.previews.length > 0) && action("Revisar entrega", () => queue("review_project", { project: p.id }, false))),
        h("fieldset", { class: "actions start" }, h("legend", null, "Exportar projeto editável"), formats,
          action("Exportar", () => {
            const chosen = formats.map(l => l.firstChild).filter(i => i.checked).map(i => i.value);
            if (!chosen.length) throw new Error("Escolha ao menos um formato.");
            return queue("export_project", { project: p.id, formats: chosen }, true);
          }))]
        : empty("Sem timeline ainda. ", h("a", { href: "#/estudio/project/start_edit" }, "Fazer a primeira montagem (start_edit)"))),
      hasTimeline && panel("Ajustar trechos e legendas", editor(p.id, p.timeline_version, () => load())),
      live,
      panel("Prévias e entregas", videos.length ? h("div", { class: "media-grid" }, videos.map(f => preview(abs(f), f)))
        : empty("Nada renderizado ainda.")),
      h("div", { class: "cols" },
        panel("Versões", p.versions.length ? table(["Versão", "Nota", "Quando", ""], [...p.versions].reverse().map(v => [
          `v${v.version}`, v.note || "—", (v.at || "").replace("T", " "),
          h("div", { class: "actions start" },
            action("Prévia", () => queue("render_preview", { project: p.id, version: v.version }, true)),
            v.version === p.timeline_version ? h("span", { class: "muted" }, "atual") : action("Restaurar", async () => {
              await run("restore_version", { project: p.id, version: v.version });
              toast(`v${v.version} restaurada como nova versão.`);
              await load();
            }))]), "Versões") : empty("Nenhuma versão salva.")),
        panel("Fontes", p.sources.length ? h("ul", { class: "list" }, p.sources.map(s => h("li", null,
          h("span", { class: "path", title: s.path }, baseName(s.path)), badge(s.state)))) : empty("Sem fontes registradas."))),
      h("div", { class: "cols" },
        panel("Arquivos editáveis e relatórios", others.length ? h("ul", { class: "list" }, others.map(f => h("li", null,
          h("a", { href: mediaUrl(abs(f), true), download: baseName(f) }, f)))) : empty("Nenhum arquivo exportado.")),
        panel("Histórico recente", p.recent.length ? h("ul", { class: "list" }, [...p.recent].reverse().map(e => h("li", null,
          h("span", null, e.event), h("small", null, e.at.replace("T", " "))))) : empty("Sem eventos."))),
      p.brief && panel("Briefing", result(p.brief)),
    ];
  });
  root.append(box);
  load();
}

export function library(root) {
  const results = h("div", { "aria-live": "polite" }), live = h("div"), stats = h("div");
  const query = h("input", { type: "search", id: "search", placeholder: "ex.: vídeo com iluminação azul" });
  const kind = h("select", null, [["", "Todos os tipos"], ["video", "Vídeo"], ["image", "Imagem"], ["audio", "Áudio"], ["font", "Fonte"],
    ["lut", "LUT"], ["model3d", "Modelo 3D"], ["project", "Projeto"], ["document", "Documento"]].map(([v, t]) => h("option", { value: v }, t)));
  const folder = h("input", { type: "text", placeholder: "/caminho/da/pasta", autocomplete: "off" });
  const status = () => fill(stats, () => run("library_status"), s => h("p", { class: "muted" },
    `${s.files} arquivos indexados (${s.size_gb} GB) · `, Object.entries(s.by_kind).map(([k, n]) => `${k}: ${n}`).join(" · ") || "vazio"));
  const card = a => h("li", null,
    a.exists && (a.kind === "video" || a.kind === "image")
      ? h("img", { src: thumbUrl(a.path, a.kind === "video" ? (a.duration_s || 0) / 3 : 0), alt: "", loading: "lazy" })
      : h("div", { class: "noimg", "aria-hidden": "true" }, a.kind),
    h("strong", { title: a.path }, baseName(a.path)),
    h("small", null, [a.kind, a.width && `${a.width}×${a.height}`, a.duration_s && `${a.duration_s.toFixed(1)} s`, !a.exists && "arquivo ausente"]
      .filter(Boolean).join(" · ")),
    h("small", { class: "muted" }, a.tags.join(", ")),
    a.exists && h("div", { class: "actions start" }, h("a", { href: mediaUrl(a.path, true), download: baseName(a.path) }, "Baixar"),
      h("a", { href: `#/analisador/${encodeURIComponent(a.path)}` }, "Analisar")));
  const search = () => fill(results, () => run("search_assets", { query: query.value.trim(), kind: kind.value, limit: 48 }), r => r.items.length
    ? [h("p", { class: "muted" }, `${r.items.length} de ${r.total} resultados`), h("ul", { class: "thumbs" }, r.items.map(card))]
    : empty("Nada encontrado. Indexe uma pasta ou mude a busca."));
  root.append(head("Biblioteca", "Acervo local: só as pastas que você indexar; nada é copiado."),
    h("div", { class: "cols" },
      panel("Buscar", h("form", { class: "inline", role: "search", onsubmit: e => { e.preventDefault(); search(); } },
        field("Termos", query), field("Tipo", kind), h("button", { class: "primary" }, "Buscar")), stats),
      panel("Indexar pasta", h("form", { class: "inline", onsubmit: async e => {
        e.preventDefault();
        if (!folder.value.trim()) return toast("Informe a pasta.", true);
        try {
          const { job_id } = await enqueue("index_folder", { folder: folder.value.trim() });
          live.replaceChildren(watch(job_id, () => { status(); search(); }));
        } catch (err) { toast(err.message, true); }
      } }, field("Pasta", folder), h("button", null, "Indexar"),
        action("Remover do índice", async () => {
          if (!folder.value.trim()) throw new Error("Informe a pasta.");
          if (!await confirmDialog("Tirar esta pasta do índice? Os arquivos continuam no lugar.")) return;
          const r = await run("forget_folder", { folder: folder.value.trim() }, { confirm: true });
          toast(`${r.removed_from_index} itens removidos do índice.`);
          status(); search();
        })), live,
        action("Procurar duplicados", async () => {
          const d = await run("find_duplicates");
          live.replaceChildren(d.groups.length ? result(d) : empty("Nenhum arquivo duplicado."));
        }))),
    panel("Resultados", results), momentSearch());
  status();
  search();
}

export function memoryView(root) {
  const project = h("input", { type: "text", placeholder: "opcional", autocomplete: "off" });
  const domain = h("select", null, ["", "profissional", "pessoal", "comercial", "musical", "experimental"].map(d => h("option", { value: d }, d || "todos / global")));
  const scope = () => ({ project: project.value.trim(), domain: domain.value });
  const prefs = h("div", { "aria-live": "polite" }), why = h("div", { "aria-live": "polite" }), records = h("div", { "aria-live": "polite" });
  const text = h("textarea", { rows: "3", placeholder: "ex.: as legendas estão poluídas, sempre deixe mais simples" });
  // o registro pode estar em outro escopo que o filtro: esquece exatamente o escopo que o originou
  const fromScope = s => s.startsWith("project:") ? { project: s.slice(8) } : s.startsWith("domain:") ? { domain: s.slice(7) } : {};
  const load = () => {
    fill(prefs, () => run("get_creative_profile", { ...scope(), min_confidence: 0 }), r => {
      const rows = Object.entries(r.preferences);
      return rows.length ? table(["Preferência", "Valor", "Escopo", "Confiança", ""], rows.map(([key, p]) => [
        key, Array.isArray(p.value) ? p.value.join(", ") : String(p.value), p.scope, `${Math.round(p.confidence * 100)}%`,
        h("div", { class: "actions" },
          action("Por quê?", async () => fill(why, () => run("explain_preference", { key, ...scope() }), x => panel(`Por que ${key}`, result(x)))),
          action("Esquecer", async () => {
            if (!await confirmDialog(`Esquecer “${key}” no escopo ${p.scope}? O histórico também é apagado.`)) return;
            await run("forget", { key, ...fromScope(p.scope) }, { confirm: true });
            toast("Preferência esquecida.");
            why.replaceChildren();
            load();
          }, "danger"))]), "Preferências")
        : empty("Nenhuma preferência aprendida neste escopo. Dê um feedback abaixo.");
    });
    fill(records, () => run("recall", { limit: 30, kind: "feedback" }), r => r.items.length
      ? h("ul", { class: "list" }, r.items.map(i => h("li", null, h("span", null, i.value.text || i.key),
        h("small", null, `${i.scope} · ${i.created}`),
        action("Esquecer", async () => {
          if (!await confirmDialog("Apagar este registro de feedback?")) return;
          await run("forget", { memory_id: i.id }, { confirm: true });
          load();
        }, "danger"))))
      : empty("Nenhum feedback registrado."));
  };
  root.append(head("Memória", "Preferências aprendidas por feedback. O escopo mais específico vence."),
    panel("Escopo", h("form", { class: "inline", onsubmit: e => { e.preventDefault(); why.replaceChildren(); load(); } },
      field("Projeto", project), field("Domínio", domain), h("button", null, "Aplicar"))),
    panel("Perfil e preferências", prefs), why,
    h("div", { class: "cols" },
      panel("Dar feedback", h("form", { class: "form", onsubmit: async e => {
        e.preventDefault();
        if (!text.value.trim()) return toast("Escreva o feedback.", true);
        try {
          const r = await run("register_feedback", { text: text.value.trim(), ...scope() });
          toast(r.learned.length ? `Aprendido: ${[...new Set(r.learned.map(l => l.key))].join(", ")}` : "Registrado, sem preferência extraída.");
          text.value = "";
          load();
        } catch (err) { toast(err.message, true); }
      } }, field("Feedback (usa o escopo acima)", text), h("div", null, h("button", { class: "primary" }, "Registrar")))),
      panel("Feedbacks recentes", records)));
  load();
}

export function tasks(root, [id]) {
  const box = h("div");
  const filter = h("select", { "aria-label": "Filtrar por situação" }, [["", "Todas"], ["running", "Executando"], ["queued", "Na fila"],
    ["done", "Concluídas"], ["failed", "Falharam"], ["cancelled", "Canceladas"], ["interrupted", "Interrompidas"], ["blocked", "Bloqueadas"]]
    .map(([v, t]) => h("option", { value: v }, t)));
  let last = "", timer;
  const load = async () => {
    clearTimeout(timer);
    try {
      const data = await api(`/api/jobs?limit=60&status=${filter.value}`);
      const sig = JSON.stringify(data);
      // não redesenha enquanto o foco está na tabela, para não perder o teclado
      if (sig !== last && !(box.contains(document.activeElement) && document.activeElement.tagName === "BUTTON" && !document.activeElement.disabled)) {
        last = sig;
        box.replaceChildren(panel(`Fila · ${Object.entries(data.counts).map(([k, n]) => `${n} ${STATUS[k] || k}`).join(" · ") || "vazia"}`,
          jobTable(data.jobs, async () => { last = ""; await load(); })));
      }
      timer = setTimeout(() => box.isConnected && load(), data.jobs.some(j => isOpen(j.status)) ? 1000 : 4000);
    } catch (e) { box.replaceChildren(empty(e.message)); }
  };
  filter.addEventListener("change", () => { last = ""; load(); });
  root.append(head("Tarefas", "Operações longas, com progresso ao vivo.", filter),
    id ? panel("Detalhe", watch(decodeURIComponent(id))) : "", box);
  load();
}

export function settings(root) {
  const box = h("div"), live = h("div");
  const load = () => fill(box, () => api("/api/config"), c => [
    panel("Cache",
      h("p", null, `${c.cache.size_mb} MB de análises (${c.cache.files} arquivos) e ${c.cache.render_segments_mb} MB de trechos de render. Limite: ${c.cache.limit_gb} GB.`),
      h("p", { class: "muted path" }, c.cache.dir),
      h("div", { class: "actions start" },
        action("Aplicar limite", async () => {
          if (!await confirmDialog("Remover do cache o que passar do limite configurado?")) return;
          const r = await run("cache_clean", {}, { confirm: true });
          toast(`${r.removed} itens removidos.`); load();
        }),
        action("Limpar todo o cache", async () => {
          if (!await confirmDialog("Apagar todo o cache? Análises e prévias serão refeitas quando necessário. Projetos e entregas ficam.")) return;
          const r = await run("cache_clean", { everything: true }, { confirm: true });
          toast(`${r.removed} itens removidos.`); load();
        }, "danger"))),
    panel("Diagnóstico", h("p", { class: "muted" }, "Testa de verdade cada integração (codifica, abre, converte)."),
      action("Rodar diagnóstico", async () => {
        const { job_id } = await enqueue("run_diagnostics");
        live.replaceChildren(watch(job_id, () => load()));
      }, "primary"), live,
      table(["Programa", "Situação", "Uso"], Object.entries(c.integrations).map(([n, i]) => [n, badge(i.status), i.use]), "Integrações")),
    panel("Modelos", table(["Modelo", "Situação", "Tamanho", "Uso", "Licença"], c.models.map(m => [
      m.name, badge(m.installed ? "found" : "unavailable"), `${m.size_mb} MB`, m.use, m.license]), "Modelos"),
      h("p", { class: "muted" }, "Instalação de modelos é feita pela CLI: omnivision models install NOME.")),
    panel("Configuração atual (somente leitura)", table(["Chave", "Valor"], Object.entries(c.config).map(([k, v]) => [
      h("code", null, k), h("span", { class: "path" }, Array.isArray(v) ? v.join(", ") : String(v) || "—")]), "Configuração")),
  ]);
  root.append(head("Ajustes", "Altere valores no config.toml ou por variáveis OMNIVISION_*."), box);
  load();
}
