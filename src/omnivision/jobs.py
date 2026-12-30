"""Fila persistente de tarefas, com dependências, progresso, cancelamento e retomada.

As tarefas ficam no `studio.db` e são executadas por até dois processos `omnivision worker`, iniciados sob
demanda e encerrados quando a fila acaba. Fechar o cliente MCP não interrompe o trabalho. Um fluxo é um
conjunto de tarefas ligadas: as etapas prontas são os pontos de retomada.
"""

from __future__ import annotations

import json
import os
import re
import signal
import subprocess
import sys
import threading
import time
from typing import Any

import fcntl

from .core import Job, OmniError, config, current_job, log, trim_cache
from .store import db, dumps, new_id

WORKERS = 2
OPEN = ("queued", "running")
MAX_ATTEMPTS = 2  # retomadas automáticas após queda do processo


# --------------------------------------------------------------------------------- envio
def _insert(con, operation: str, params: dict, priority: int, depends: list[str], state: dict) -> str:
    jid, now = new_id("job"), time.time()
    con.execute("INSERT INTO jobs(id,operation,params,status,priority,depends,state,created,updated)"
                " VALUES(?,?,?,?,?,?,?,?,?)",
                (jid, operation, dumps(params), "queued", int(priority), dumps(depends), dumps(state), now, now))
    return jid


def submit(operation: str, params: dict | None = None, priority: int = 5, after: list[str] | None = None,
           start: bool = True) -> dict:
    """Põe uma operação na fila (prioridade 1 = primeiro). after: ids que precisam terminar antes."""
    from . import ops
    ops.check(operation, params or {})
    with db() as con:
        for d in after or []:
            if not con.execute("SELECT 1 FROM jobs WHERE id=?", (d,)).fetchone():
                raise OmniError(f"Tarefa inexistente em 'after': {d}")
        jid = _insert(con, operation, params or {}, priority, after or [], {})
    if start:
        ensure_worker()
    return {"job_id": jid, "status": "queued"}


def submit_workflow(steps: list[dict], name: str = "", start: bool = True) -> dict:
    """Fluxo com dependências. Cada etapa: {id, operation, params, after}. Um parâmetro "$etapa.campo"
    recebe o resultado de outra etapa (a dependência é criada sozinha)."""
    from . import ops
    if not steps or len(steps) > 60:
        raise OmniError("Um fluxo precisa de 1 a 60 etapas.")
    ids = [str(s.get("id") or f"etapa{i + 1}") for i, s in enumerate(steps)]
    if len(set(ids)) != len(ids):
        raise OmniError("Etapas com id repetido.")
    deps: dict[str, set[str]] = {}
    for sid, s in zip(ids, steps):
        refs = set(re.findall(r'"\$([\w-]+)[."]', dumps(s.get("params") or {})))
        deps[sid] = set(s.get("after") or []) | refs
        if unknown := deps[sid] - set(ids):
            raise OmniError(f"Etapa '{sid}' depende de etapas inexistentes: {', '.join(sorted(unknown))}")
        ops.check(s.get("operation", ""), s.get("params") or {})
    order: list[str] = []
    while len(order) < len(ids):
        ready = [i for i in ids if i not in order and deps[i] <= set(order)]
        if not ready:
            raise OmniError("O fluxo tem dependência circular.")
        order += ready
    jobs: dict[str, str] = {}
    wid, by = new_id("wf"), dict(zip(ids, steps))
    with db() as con:
        for i, sid in enumerate(order):
            s = by[sid]
            jobs[sid] = _insert(con, s["operation"], s.get("params") or {}, s.get("priority", 5),
                                [jobs[d] for d in sorted(deps[sid])],
                                {"workflow": wid, "step": sid, "name": name, "refs": {d: jobs[d] for d in deps[sid]}})
    if start:
        ensure_worker()
    return {"workflow_id": wid, "steps": jobs}


# ------------------------------------------------------------------------------- consulta
def _public(r, full: bool = False) -> dict:
    st = json.loads(r["state"])
    out = {"job_id": r["id"], "operation": r["operation"], "status": r["status"], "progress": round(r["progress"], 2),
           "step": r["step"], "error": r["error"], "attempts": r["attempts"]}
    if st.get("workflow"):
        out |= {"workflow_id": st["workflow"], "workflow_step": st["step"]}
    if r["started"]:
        out["elapsed_s"] = round((time.time() if r["status"] == "running" else r["updated"]) - r["started"], 1)
    if full and r["result"]:
        out["result"] = json.loads(r["result"])
    return {k: v for k, v in out.items() if v is not None}


def _alive(pid: int | None) -> bool:
    if not pid:
        return False
    try:
        with open(f"/proc/{pid}/cmdline", "rb") as fh:
            return b"worker" in fh.read() or pid == os.getpid()
    except OSError:
        return False


def recover() -> int:
    """Tarefas cujo processo morreu voltam para a fila (ou ficam 'interrupted' após 2 tentativas).
    As `dist:*` têm posse com prazo própria (distributed.py) e ficam de fora aqui e em `_claim`."""
    n = 0
    with db() as con:
        for r in con.execute("SELECT * FROM jobs WHERE status='running' AND operation NOT LIKE 'dist:%'").fetchall():
            if not _alive(r["pid"]):
                again = r["attempts"] < MAX_ATTEMPTS and not r["cancel"]
                con.execute("UPDATE jobs SET status=?, pid=NULL, error=?, updated=? WHERE id=?",
                            ("queued" if again else "interrupted",
                             None if again else "O processo foi encerrado antes de terminar.", time.time(), r["id"]))
                n += 1
    return n


def get_job(job_id: str) -> dict:
    """Situação e resultado de uma tarefa (job_...) ou de um fluxo inteiro (wf_...)."""
    recover()
    with db() as con:
        if job_id.startswith("wf_"):
            rows = con.execute("SELECT * FROM jobs WHERE json_extract(state,'$.workflow')=? ORDER BY created, rowid",
                               (job_id,)).fetchall()
        else:
            rows = con.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchall()
    if not rows:
        raise OmniError(f"Tarefa não encontrada: {job_id}")
    if not job_id.startswith("wf_"):
        return _public(rows[0], full=True)
    steps = [_public(r) for r in rows]
    states = {s["status"] for s in steps}
    status = "running" if states & set(OPEN) else "done" if states == {"done"} else \
        next(s for s in ("failed", "interrupted", "cancelled", "blocked") if s in states)
    return {"workflow_id": job_id, "status": status, "progress": round(sum(s["progress"] for s in steps) / len(steps), 2),
            "steps": steps, "result": json.loads(rows[-1]["result"]) if rows[-1]["result"] else None}


def list_jobs(status: str = "", limit: int = 20) -> dict:
    recover()
    with db() as con:
        rows = con.execute("SELECT * FROM jobs" + (" WHERE status=?" if status else "")
                           + " ORDER BY created DESC, rowid DESC LIMIT ?", ((status,) if status else ()) + (limit,)).fetchall()
        counts = dict(con.execute("SELECT status, COUNT(*) FROM jobs GROUP BY status").fetchall())
    return {"counts": counts, "jobs": [_public(r) for r in rows]}


def _ids(con, job_id: str) -> list[str]:
    rows = con.execute("SELECT id FROM jobs WHERE id=? OR json_extract(state,'$.workflow')=?", (job_id, job_id)).fetchall()
    if not rows:
        raise OmniError(f"Tarefa não encontrada: {job_id}")
    return [r["id"] for r in rows]


def cancel_job(job_id: str) -> dict:
    """Cancela uma tarefa ou um fluxo. O que está em execução para em até um segundo."""
    with db() as con:
        for i in _ids(con, job_id):
            con.execute("UPDATE jobs SET cancel=1, updated=? WHERE id=? AND status='running'", (time.time(), i))
            con.execute("UPDATE jobs SET status='cancelled', cancel=1, updated=? WHERE id=? AND status IN "
                        "('queued','blocked')", (time.time(), i))
    return {"job_id": job_id, "cancelling": True}


def resume_job(job_id: str) -> dict:
    """Recoloca na fila o que falhou, foi cancelado ou interrompido. Etapas prontas não são refeitas."""
    recover()
    with db() as con:
        n = sum(con.execute("UPDATE jobs SET status='queued', cancel=0, error=NULL, attempts=0, progress=0, updated=?"
                            " WHERE id=? AND status IN ('failed','cancelled','interrupted','blocked')",
                            (time.time(), i)).rowcount for i in _ids(con, job_id))
    if n:
        ensure_worker()
    return {"job_id": job_id, "requeued": n}


def wait(job_id: str, timeout: float = 60) -> dict:
    """Espera terminar (até `timeout` segundos) e devolve a situação."""
    limit = time.monotonic() + min(timeout, 600)
    while True:
        current_job.get().check()
        r = get_job(job_id)
        if r["status"] not in OPEN or time.monotonic() > limit:
            return r
        time.sleep(0.3)


def purge(days: float = 30) -> dict:
    """Remove do histórico as tarefas encerradas há mais de `days` dias (não apaga entregas)."""
    with db() as con:
        n = con.execute("DELETE FROM jobs WHERE status NOT IN ('queued','running') AND updated < ?",
                        (time.time() - days * 86400,)).rowcount
    return {"removed": n}


# ------------------------------------------------------------------------------- execução
def ensure_worker() -> bool:
    """Inicia um executor em segundo plano se houver vaga."""
    if os.environ.get("OMNIVISION_NO_WORKER"):
        return False
    path = config().data_dir / "worker.log"
    if path.is_file() and path.stat().st_size > 5_000_000:
        path.replace(path.with_suffix(".log.1"))
    with open(path, "ab") as out:
        subprocess.Popen([sys.executable, "-m", "omnivision.cli", "worker"], stdin=subprocess.DEVNULL, stdout=out,
                         stderr=out, start_new_session=True, cwd="/")
    return True


def _claim() -> dict | None:
    """Pega a próxima tarefa pronta: dependências concluídas, maior prioridade, mais antiga."""
    with db() as con:
        rows = con.execute("SELECT * FROM jobs WHERE status='queued' AND operation NOT LIKE 'dist:%'"
                           " ORDER BY priority, created, rowid").fetchall()
        for r in rows:
            deps = json.loads(r["depends"])
            states = [con.execute("SELECT status FROM jobs WHERE id=?", (d,)).fetchone() for d in deps]
            states = [s["status"] if s else "failed" for s in states]
            if any(s in ("failed", "cancelled", "blocked", "interrupted") for s in states):
                con.execute("UPDATE jobs SET status='blocked', error='Uma etapa anterior não terminou.', updated=?"
                            " WHERE id=?", (time.time(), r["id"]))
            elif all(s == "done" for s in states):
                con.execute("UPDATE jobs SET status='running', pid=?, attempts=attempts+1, started=?, updated=?, "
                            "progress=0 WHERE id=?", (os.getpid(), time.time(), time.time(), r["id"]))
                return dict(r)
    return None


def _resolve(value: Any, refs: dict[str, str]) -> Any:
    if isinstance(value, dict):
        return {k: _resolve(v, refs) for k, v in value.items()}
    if isinstance(value, list):
        return [_resolve(v, refs) for v in value]
    m = re.fullmatch(r"\$([\w-]+)((?:\.[\w-]+)*)", value) if isinstance(value, str) else None
    if not m or m.group(1) not in refs:
        return value
    with db() as con:
        out = json.loads(con.execute("SELECT result FROM jobs WHERE id=?", (refs[m.group(1)],)).fetchone()["result"])
    for part in filter(None, m.group(2).split(".")):
        try:
            out = out[int(part)] if isinstance(out, list) else out[part]
        except (KeyError, IndexError, ValueError, TypeError) as exc:
            raise OmniError(f"O resultado de '{m.group(1)}' não tem o campo '{part}'.") from exc
    return out


def _wait_resources(job: Job) -> None:
    """Antes de começar: espera a máquina ter folga de memória e temperatura (até 5 minutos)."""
    from .core import ram_available_mb
    from .perf import gpu_temperature
    began, limit = time.monotonic(), time.monotonic() + 300
    while (ram_available_mb() < 700 or (gpu_temperature() or 0) > config().max_gpu_temp_c) and time.monotonic() < limit:
        if time.monotonic() - began < 3:  # espera calada parecia travamento
            log().warning("job aguardando recursos: %s MB de RAM livres, GPU %s °C", ram_available_mb(), gpu_temperature())
        job.check()
        time.sleep(3)


def _execute(r: dict) -> None:
    from . import ops
    job, done, last = Job(), threading.Event(), [0.0]

    def progress(f: float, step: str) -> None:
        if time.monotonic() - last[0] > 0.4 or f >= 1:
            last[0] = time.monotonic()
            with db() as con:
                con.execute("UPDATE jobs SET progress=?, step=?, updated=? WHERE id=?", (f, step, time.time(), r["id"]))

    def watch() -> None:  # cancelamento pedido por outro processo
        while not done.wait(0.5):
            with db() as con:
                row = con.execute("SELECT cancel FROM jobs WHERE id=?", (r["id"],)).fetchone()
            if not row or row["cancel"]:
                job.cancel.set()
                return

    job.progress = progress
    token = current_job.set(job)
    threading.Thread(target=watch, daemon=True).start()
    status, result, error = "done", None, None
    try:
        _wait_resources(job)
        params = _resolve(json.loads(r["params"]), json.loads(r["state"]).get("refs", {}))
        result = ops.run(r["operation"], params)
    except OmniError as exc:
        status, error = ("cancelled" if job.cancel.is_set() else "failed"), str(exc)
    except Exception as exc:
        log().exception("tarefa %s", r["id"])
        status, error = "failed", f"Erro interno ({type(exc).__name__}); detalhes no log local."
    finally:
        done.set()
        current_job.reset(token)
    with db() as con:
        con.execute("UPDATE jobs SET status=?, result=?, error=?, progress=CASE WHEN ?='done' THEN 1 ELSE progress END,"
                    " pid=NULL, updated=? WHERE id=?",
                    (status, dumps(result) if result is not None else None, error, status, time.time(), r["id"]))


def _shutdown(*_) -> None:
    raise SystemExit(143)


def work(idle: float = 3.0) -> int:
    """Processa a fila até esvaziar. Chamado por `omnivision worker`."""
    for slot in range(WORKERS):
        lock = open(config().data_dir / f"worker{slot}.lock", "a")
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            break
        except BlockingIOError:
            lock.close()
    else:
        return 0  # já há executores suficientes
    if threading.current_thread() is threading.main_thread():
        signal.signal(signal.SIGTERM, _shutdown)
    done, last = 0, time.monotonic()
    try:
        while time.monotonic() - last < idle:
            recover()
            if r := _claim():
                _execute(r)
                done += 1
                last = time.monotonic()
            else:
                time.sleep(0.25)
    finally:
        lock.close()
    if done:  # só depois de soltar a vaga: um job enviado durante a limpeza precisa de um executor novo que consiga entrar
        trim_cache()
    return done
