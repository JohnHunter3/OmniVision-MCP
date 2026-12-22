// Acompanhamento ao vivo de uma tarefa ou fluxo.
import { h, api, badge, action, errorBox, toast } from "./ui.js";
import { result } from "./results.js";

export const isOpen = s => s === "queued" || s === "running";

export function progress(job) {
  const bar = h("progress", { max: "1", "aria-label": `Progresso de ${job.operation || job.job_id || job.workflow_id}` });
  if (job.status !== "running" || job.progress > 0) bar.value = job.progress || 0;
  return bar;
}

export function controls(job, refresh) {
  const id = job.job_id || job.workflow_id;
  const post = async (verb, message) => { await api(`/api/jobs/${encodeURIComponent(id)}/${verb}`, {}); toast(message); await refresh(); };
  if (isOpen(job.status)) return action("Cancelar", () => post("cancel", "Cancelamento pedido."));
  if (job.status !== "done") return action("Retomar", () => post("resume", "Tarefa de volta à fila."));
  return null;
}

export function watch(id, onDone) {
  const box = h("div", { class: "watch", "aria-live": "polite" });
  let timer, last = "";
  async function tick() {
    clearTimeout(timer);
    try {
      const job = await api(`/api/jobs/${encodeURIComponent(id)}`);
      const sig = JSON.stringify(job);
      if (sig !== last) {
        last = sig;
        box.replaceChildren(...[
          h("div", { class: "jobline" }, badge(job.status), h("strong", null, job.operation || "fluxo"), h("code", null, id),
            job.step && isOpen(job.status) && h("span", { class: "muted" }, job.step), controls(job, tick)),
          progress(job),
          job.error && errorBox(new Error(job.error)),
          job.steps && h("ul", { class: "steps" }, job.steps.map(s => h("li", null, badge(s.status), ` ${s.workflow_step} · ${s.operation}`,
            s.error && h("small", null, ` ${s.error}`)))),
          job.result !== null && job.result !== undefined && result(job.result),
        ].filter(Boolean));
      }
      if (isOpen(job.status)) schedule();
      else if (job.status === "done" && onDone) { onDone(job); onDone = null; }
    } catch (e) { box.replaceChildren(errorBox(e)); }
  }
  const schedule = () => { timer = setTimeout(() => (box.isConnected ? tick() : null), 900); };
  tick();
  return box;
}
