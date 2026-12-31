"""Simulação local de render distribuído: um coordenador e workers isolados em diretórios. Desligada por padrão.

Nada aqui abre rede nem é chamado pelo produto: `render()` continua sendo o caminho normal. O coordenador usa a
própria fila (`jobs`, operações `dist:*`, que os executores comuns ignoram). Cada worker é um processo local que só
enxerga a sua pasta: recebe cópias das entradas identificadas por SHA-256 e parâmetros tipados, nunca caminhos,
comandos ou o banco. A posse de uma tarefa tem prazo, renovado por sinal de vida. Não há promessa de execução única:
o que se garante é que só a tentativa vigente confirma um artefato, e que repetir a confirmação não muda nada.
"""

from __future__ import annotations

import contextlib
import functools
import hashlib
import json
import math
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path

from . import __version__, host, render
from .core import OmniError, config, content_id, current_job, digest, file_lock, heavy_slot, run, tool, write_atomic
from .store import db, dumps
from .timeline import FITS, LOOKS, TRANSITIONS, layout, validate

PROTOCOL = 1
OPERATION = "dist:render_piece"
MAX_ATTEMPTS = 3
CLIP_FIELDS = ("src", "in", "out", "speed", "fit", "focus", "zoom", "freeze", "stabilize", "transition")
LOOK_NUMBERS = ("brightness", "contrast", "saturation", "gamma")


@functools.lru_cache(maxsize=1)
def version() -> dict:
    """O que precisa ser idêntico para o trecho de um worker valer como o do coordenador."""
    ffmpeg = run([tool("ffmpeg"), "-version"]).stdout.decode(errors="replace").splitlines()[0]
    return {"protocol": PROTOCOL, "package": __version__, "engine": render.ENGINE, "ffmpeg": ffmpeg}


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        while chunk := fh.read(4 << 20):
            h.update(chunk)
    return h.hexdigest()


# ------------------------------------------------------------------------------- plano (sem efeitos na fila)
@dataclass
class Task:
    id: str
    spec: dict  # o que o worker recebe
    segment: str  # nome do trecho no cache do render normal


def plan(tl: dict, width: int, height: int, quality: str) -> tuple[list[Task], dict[str, Path]]:
    """Uma tarefa por trecho, na ordem da timeline. `blobs` (nome por hash -> origem) fica só no coordenador."""
    tl = validate(tl)
    blobs: dict[str, Path] = {}
    names: dict[str, str] = {}

    def ref(path: str) -> str:
        if path not in names:
            p = Path(path)
            names[path] = sha256(p) + p.suffix.lower()
            blobs[names[path]] = p
        return "in:" + names[path]

    lay, tasks = layout(tl), []
    lut = tl["look"].get("lut")
    for piece in render._pieces(tl):
        index = [i for i in (piece.get("a"), piece["b"]) if i is not None]
        clips = [{k: v for k, v in tl["video"][i].items() if k in CLIP_FIELDS} for i in index]
        for c in clips:
            if not c["src"].startswith("color:"):
                c["src"] = ref(c["src"])
        look = {k: tl["look"][k] for k in ("preset", *LOOK_NUMBERS) if k in tl["look"]}
        if lut:
            look["lut"] = ref(lut)
        args = {"piece": {k: v for k, v in piece.items() if k not in ("a", "b")}, "clips": clips, "look": look,
                "width": width, "height": height, "fps": tl["fps"], "quality": quality, "threads": config().threads}
        inputs = sorted({v[3:] for v in [c["src"] for c in clips] + [look.get("lut", "")] if v.startswith("in:")})
        spec = {"operation": OPERATION, "version": version(), "inputs": inputs, "args": args,
                "needs": {"pixels": width * height, "encoder": "libx264"}}
        key = hashlib.sha256(dumps(spec).encode()).hexdigest()

        # a mesma chave de render._segments; test_distributed falha se as duas divergirem
        full = [{x: v for x, v in tl["video"][i].items() if x not in ("id", "note", "gain_db", "mute")}
                for i in index]
        ids = {c["src"]: content_id(Path(c["src"])) for c in full if not c["src"].startswith("color:")}
        lut_id = content_id(Path(lut)) if lut else None
        segment = digest([render.ENGINE, {x: v for x, v in piece.items() if x not in ("a", "b")}, full,
                          [ids.get(c["src"]) for c in full], [lay[i]["frames"] for i in index], tl["look"], lut_id,
                          width, height, tl["fps"], quality])
        tasks.append(Task("dist_" + key[:24], spec, segment))
    return tasks, blobs


# ------------------------------------------------------------------------------------- worker (processo isolado)
def _require(ok: bool, what: str) -> None:
    if not ok:
        raise OmniError(f"Tarefa recusada: {what}.")


def _number(v, lo: float, hi: float) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) and lo <= v <= hi


def _whole(v, lo: int, hi: int) -> bool:
    return type(v) is int and lo <= v <= hi


def check_spec(spec: dict) -> None:
    """Só a operação permitida, com os tipos e limites esperados. Os valores vão para um grafo de filtros."""
    _require(spec.get("operation") == OPERATION, "operação não permitida")
    _require(spec.get("version") == version(), "versão incompatível")
    inputs, a = spec.get("inputs"), spec.get("args")
    _require(isinstance(inputs, list) and all(isinstance(n, str) and re.fullmatch(r"[0-9a-f]{64}\.[a-z0-9]{1,5}", n)
                                              for n in inputs), "entradas inválidas")
    _require(isinstance(a, dict) and set(a) == {"piece", "clips", "look", "width", "height", "fps", "quality",
                                                "threads"}, "parâmetros inesperados")
    _require(_whole(a["width"], 2, 4096) and _whole(a["height"], 2, 4096) and _number(a["fps"], 1, 120)
             and _whole(a["threads"], 0, 64) and a["quality"] in ("preview", "final"), "formato inválido")
    p, clips, look = a["piece"], a["clips"], a["look"]
    body = isinstance(p, dict) and p.get("kind") == "body"
    _require(body or (isinstance(p, dict) and TRANSITIONS.get(p.get("kind")) is not None), "trecho desconhecido")
    offsets = ("b_off",) if body else ("a_off", "b_off")
    _require(set(p) == {"kind", "n", *offsets} and _whole(p["n"], 1, 10**6)
             and all(_whole(p[k], 0, 10**8) for k in offsets), "trecho inválido")
    _require(isinstance(clips, list) and len(clips) == len(offsets), "número de clipes")
    for c in clips:
        _require(isinstance(c, dict) and set(c) <= set(CLIP_FIELDS), "clipe com campo desconhecido")
        src = c.get("src")
        _require(isinstance(src, str) and (bool(re.fullmatch(r"color:#[0-9a-fA-F]{6}", src))
                                           or (src.startswith("in:") and src[3:] in inputs)), "origem não declarada")
        _require(_number(c.get("in"), 0, 1e6) and _number(c.get("out"), 0, 1e6) and _number(c.get("speed"), 0.1, 10)
                 and c.get("fit") in FITS, "clipe inválido")
        for name, lo, hi in (("focus", 0, 1), ("zoom", 1, 4)):
            if name in c or name == "focus":
                v = c.get(name)
                _require(isinstance(v, list) and len(v) == 2 and all(_number(x, lo, hi) for x in v), f"{name} inválido")
        _require(all(type(c.get(k, False)) is bool for k in ("freeze", "stabilize")), "opção inválida")
        if t := c.get("transition"):
            _require(isinstance(t, dict) and t.get("type") in TRANSITIONS and _number(t.get("duration"), 0, 3),
                     "transição inválida")
    _require(isinstance(look, dict) and set(look) <= {"preset", "lut", *LOOK_NUMBERS}
             and look.get("preset", "natural") in LOOKS
             and all(_number(look[k], -10, 10) for k in LOOK_NUMBERS if k in look), "look inválido")
    if "lut" in look:
        _require(isinstance(look["lut"], str) and look["lut"].startswith("in:") and look["lut"][3:] in inputs,
                 "LUT não declarada")


def execute(folder: Path) -> None:
    """Corpo do worker: confere a tarefa e as entradas, gera o trecho em `out/` e declara o hash dele."""
    lease = json.loads((folder / "task.json").read_text(encoding="utf-8"))
    out = folder / "out"
    done, stop = {"attempt": lease["attempt"]}, threading.Event()

    def beat() -> None:
        while not stop.wait(lease["beat"]):
            (out / "beat").touch()

    threading.Thread(target=beat, daemon=True).start()
    try:
        spec, sim = lease["spec"], lease.get("sim") or {}
        check_spec(spec)
        local = {}
        for name in spec["inputs"]:
            path = folder / "in" / name
            _require(path.is_file() and sha256(path) == name.split(".")[0], "hash de entrada não confere")
            local["in:" + name] = str(path)
        if sim.get("stall"):  # worker que perde contato: para o sinal de vida e entrega depois
            stop.set()
            time.sleep(sim["stall"])
        time.sleep(sim.get("sleep", 0))  # worker lento, mas vivo
        a = spec["args"]
        clips = [{**c, "src": local.get(c["src"], c["src"])} for c in a["clips"]]
        look = {**a["look"], **({"lut": local[a["look"]["lut"]]} if "lut" in a["look"] else {})}
        piece = dict(a["piece"])
        piece.update({"b": 0} if len(clips) == 1 else {"a": 0, "b": 1})
        config().threads = a["threads"]
        part = out / "piece.mp4"
        cmd = render._piece_cmd({"fps": a["fps"], "video": clips, "look": look}, piece, a["width"], a["height"],
                                a["quality"])
        # sem sessão própria: matar o worker mata o ffmpeg junto
        r = subprocess.run([*cmd, str(part)], stdin=subprocess.DEVNULL, capture_output=True, cwd=folder,
                           timeout=config().timeout_s)
        _require(r.returncode == 0, "ffmpeg falhou: " + r.stderr.decode(errors="replace")[-300:])
        done["sha"] = sha256(part)
        if sim.get("corrupt"):
            with part.open("ab") as fh:
                fh.write(b"x")
    except (OmniError, OSError, subprocess.SubprocessError) as exc:
        done["error"] = str(exc)
    finally:
        stop.set()
    write_atomic(out / "result.json", json.dumps(done))


@dataclass
class Worker:
    """Visão do coordenador sobre um worker: pasta própria, capacidade declarada e, na simulação, a falha."""
    name: str
    folder: Path
    max_pixels: int = 4096 * 4096
    encoders: tuple = ("libx264",)
    version: dict = field(default_factory=version)
    sim: dict = field(default_factory=dict)  # sleep, stall, corrupt, crash (falhas provocadas)
    proc: subprocess.Popen | None = None
    lease: dict | None = None
    seen: int = 0
    alive: float = 0.0  # último sinal de vida
    copied: int = 0  # bytes de entradas enviados

    def refusal(self, spec: dict) -> str:
        if self.version != spec["version"]:
            return "versão incompatível"
        if spec["needs"]["pixels"] > self.max_pixels or spec["needs"]["encoder"] not in self.encoders:
            return "capacidade insuficiente"
        return ""

    def start(self, lease: dict, blobs: dict[str, Path], beat: float) -> None:
        for d in ("in", "out"):
            (self.folder / d).mkdir(parents=True, exist_ok=True, mode=0o700)
        shutil.rmtree(self.folder / "out")
        (self.folder / "out").mkdir(mode=0o700)
        for name in lease["spec"]["inputs"]:
            target = self.folder / "in" / name
            if not target.is_file():
                shutil.copyfile(blobs[name], target.with_suffix(".part"))  # cópia, nunca link para o original
                os.replace(target.with_suffix(".part"), target)
                self.copied += target.stat().st_size
        write_atomic(self.folder / "task.json", json.dumps({**lease, "beat": beat, "sim": self.sim}))
        env = {k: v for k, v in os.environ.items() if not k.startswith("OMNIVISION_")}
        env |= {f"XDG_{k}_HOME": str(self.folder / k.lower()) for k in ("CACHE", "DATA", "CONFIG")}
        env |= {"OMNIVISION_ALLOWED_DIRS": str(self.folder.resolve()),
                "PYTHONPATH": str(Path(__file__).resolve().parents[1])}
        with (self.folder / "worker.log").open("ab") as log:
            self.proc = subprocess.Popen([sys.executable, "-m", "omnivision.distributed", str(self.folder)],
                                         stdin=subprocess.DEVNULL, stdout=log, stderr=log, env=env, cwd=self.folder,
                                         **host.own_group())
        self.lease, self.seen, self.alive = lease, 0, time.monotonic()

    def stop(self) -> None:
        if self.proc:
            host.kill_tree(self.proc)
        self.proc = self.lease = None


# ------------------------------------------------------------------------------------------------ coordenador
class Coordinator:
    """Todo o estado fica na fila e em `root`: outra instância sobre os mesmos dois retoma de onde parou."""

    def __init__(self, root: Path, lease_s: float = 30.0):
        self.store, self.lease_s = Path(root) / "accepted", lease_s
        self.store.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.events: list[tuple[str, str, str]] = []  # (tarefa, worker, o que houve)
        self.returned = 0  # bytes recebidos dos workers

    def artifact(self, task_id: str) -> Path:
        return self.store / f"{task_id}.mp4"

    def _row(self, con, task_id: str):
        r = con.execute("SELECT * FROM jobs WHERE id=?", (task_id,)).fetchone()
        return (r, json.loads(r["state"])) if r else (None, {})

    def _set(self, con, task_id: str, state: dict, **cols) -> None:
        cols |= {"state": dumps(state), "updated": time.time()}
        con.execute(f"UPDATE jobs SET {', '.join(f'{k}=?' for k in cols)} WHERE id=?", (*cols.values(), task_id))

    def submit(self, tasks: list[Task]) -> None:
        """Idempotente: a chave do conteúdo é o id. O que está pronto e íntegro não volta para a fila."""
        with db() as con:
            for t in tasks:
                r, state = self._row(con, t.id)
                if not r:
                    now = time.time()
                    con.execute("INSERT INTO jobs(id,operation,params,status,created,updated) VALUES(?,?,?,?,?,?)",
                                (t.id, OPERATION, dumps(t.spec), "queued", now, now))
                    continue
                file = self.artifact(t.id)
                intact = r["status"] == "done" and file.is_file() and sha256(file) == state.get("sha")
                if not intact and r["status"] != "running":
                    self._set(con, t.id, {}, status="queued", cancel=0, attempts=0, error=None, result=None)

    def states(self, ids: list[str]) -> dict[str, str]:
        with db() as con:
            return {i: self._row(con, i)[0]["status"] for i in ids}

    def claim(self, worker: Worker, ids: list[str]) -> dict | None:
        """Posse com prazo da primeira tarefa livre (ou com prazo vencido) que o worker pode atender."""
        with db() as con:
            for i in ids:
                r, state = self._row(con, i)
                if r["status"] == "running" and state.get("until", 0) < time.time():
                    self.events.append((i, state.get("owner", ""), "prazo vencido"))
                    self._release(con, r, state, "O prazo venceu sem resposta.")
                    r, state = self._row(con, i)
                if r["status"] != "queued" or r["cancel"]:
                    continue
                spec = json.loads(r["params"])
                if why := worker.refusal(spec):
                    if (i, worker.name, why) not in self.events:
                        self.events.append((i, worker.name, why))
                    continue
                attempt = uuid.uuid4().hex
                self._set(con, i, {"attempt": attempt, "owner": worker.name, "until": time.time() + self.lease_s},
                          status="running", attempts=r["attempts"] + 1, pid=os.getpid())
                return {"id": i, "attempt": attempt, "spec": spec}
        return None

    def _release(self, con, r, state: dict, error: str) -> None:
        status = "cancelled" if r["cancel"] else "queued" if r["attempts"] < MAX_ATTEMPTS else "failed"
        self._set(con, r["id"], {}, status=status, pid=None, error=None if status == "queued" else error)

    def renew(self, task_id: str, attempt: str) -> bool:
        with db() as con:
            r, state = self._row(con, task_id)
            if (not r or r["status"] != "running" or r["cancel"] or state.get("attempt") != attempt
                    or state.get("until", 0) < time.time()):
                return False
            self._set(con, task_id, {**state, "until": time.time() + self.lease_s})
            return True

    def fail(self, task_id: str, attempt: str, error: str) -> None:
        with db() as con:
            r, state = self._row(con, task_id)
            if r and r["status"] == "running" and state.get("attempt") == attempt:
                self._release(con, r, state, error)

    def complete(self, task_id: str, attempt: str, sha: str, source: Path) -> str:
        """accepted | duplicate | stale | bad_hash | bad_frames. Confere a cópia do coordenador, não a do worker."""
        part = self.store / f".{task_id}.{uuid.uuid4().hex}.part"
        try:
            shutil.copyfile(source, part)
            self.returned += part.stat().st_size
            real = sha256(part)
            with db() as con:
                r, state = self._row(con, task_id)
                if r and r["status"] == "done":
                    return "duplicate" if real == sha == state.get("sha") else "stale"
                if (not r or r["status"] != "running" or r["cancel"] or state.get("attempt") != attempt
                        or state.get("until", 0) < time.time()):
                    return "stale"
                bad = "bad_hash" if real != sha else ""
                if not bad and count_frames(part) != json.loads(r["params"])["args"]["piece"]["n"]:
                    bad = "bad_frames"
                if bad:
                    self._release(con, r, state, f"Artefato recusado ({bad}).")
                    return bad
                os.replace(part, self.artifact(task_id))
                self._set(con, task_id, {**state, "sha": real}, status="done", progress=1, pid=None, error=None,
                          result=dumps({"sha256": real}))
                return "accepted"
        finally:
            part.unlink(missing_ok=True)

    def _deliver(self, w: Worker) -> None:
        lease, path = w.lease, w.folder / "out/result.json"
        answer = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {"error": "O worker terminou sem responder."}
        if "error" in answer:
            self.events.append((lease["id"], w.name, answer["error"]))
            self.fail(lease["id"], lease["attempt"], answer["error"])
        else:
            outcome = self.complete(lease["id"], answer["attempt"], answer["sha"], w.folder / "out/piece.mp4")
            self.events.append((lease["id"], w.name, outcome))
        w.proc = w.lease = None

    def run(self, tasks: list[Task], blobs: dict[str, Path], workers: list[Worker], stop_after: int | None = None,
            drain: bool = False) -> None:
        """Distribui até tudo ficar pronto. `stop_after` simula a queda do coordenador após N aceites.
        `drain` espera também as respostas atrasadas (que serão recusadas ou repetidas)."""
        ids = [t.id for t in tasks]
        try:
            while True:
                current_job.get().check()
                states = self.states(ids)
                if "cancelled" in states.values():
                    raise OmniError("Processamento cancelado.")
                if bad := [i for i, s in states.items() if s in ("failed", "blocked")]:
                    with db() as con:
                        raise OmniError(self._row(con, bad[0])[0]["error"] or "Uma tarefa falhou.")
                finished = all(s == "done" for s in states.values())
                if finished and not (drain and any(w.proc for w in workers)):
                    return
                if stop_after is not None and sum(e[2] == "accepted" for e in self.events) >= stop_after:
                    raise OmniError("Coordenador interrompido (simulação).")
                for w in workers:
                    if w.proc is None:
                        if not finished and (lease := self.claim(w, ids)):
                            w.start(lease, blobs, self.lease_s / 5)
                            if w.sim.pop("crash", False):  # interrupção no meio da tarefa
                                host.kill_tree(w.proc)
                    elif w.proc.poll() is not None:
                        self._deliver(w)
                    else:
                        with contextlib.suppress(FileNotFoundError):
                            if (mark := (w.folder / "out/beat").stat().st_mtime_ns) != w.seen:
                                w.seen, w.alive = mark, time.monotonic()
                                self.renew(w.lease["id"], w.lease["attempt"])
                        if time.monotonic() - w.alive > 4 * self.lease_s:  # mudo demais: encerra o processo
                            self.events.append((w.lease["id"], w.name, "sem sinal de vida"))
                            self.fail(w.lease["id"], w.lease["attempt"], "O worker parou de responder.")
                            w.stop()
                states = self.states(ids)
                if not any(w.proc for w in workers) and "queued" in states.values() and all(
                        w.refusal(t.spec) for w in workers for t in tasks if states[t.id] == "queued"):
                    why = sorted({e[2] for e in self.events if e[0] in ids}) or ["sem worker"]
                    with db() as con:
                        for i in (i for i, s in states.items() if s == "queued"):
                            self._set(con, i, {}, status="blocked", error="Nenhum worker atende: " + ", ".join(why))
                    continue
                time.sleep(0.02)
        finally:
            for w in workers:
                w.stop()


# ------------------------------------------------------------------------------------------------- montagem
def count_frames(path: Path) -> int:
    r = run([tool("ffprobe"), "-v", "error", "-select_streams", "v:0", "-count_packets", "-show_entries",
             "stream=nb_read_packets", "-of", "csv=p=0", str(path)], check=False)
    text = r.stdout.decode().strip().strip(",")
    return int(text) if r.returncode == 0 and text.isdigit() else -1


def frame_hashes(path: Path) -> list[str]:
    r = run([tool("ffmpeg"), "-v", "error", "-nostdin", "-i", str(path), "-map", "0:v:0", "-f", "framemd5", "-"])
    return [line.rsplit(",", 1)[1].strip() for line in r.stdout.decode().splitlines() if not line.startswith("#")]


def check_delivery(path: Path, frames: int, fps: float, reference: Path | None = None) -> dict:
    """Quadros, intervalo entre eles, deriva de áudio e, com `reference`, igualdade quadro a quadro."""
    r = run([tool("ffprobe"), "-v", "error", "-show_entries", "packet=stream_index,pts_time:stream=index,codec_type,duration",
             "-of", "json", str(path)])
    data = json.loads(r.stdout)
    streams = {s["codec_type"]: s for s in data["streams"]}
    pts = sorted(float(p["pts_time"]) for p in data["packets"] if p["stream_index"] == streams["video"]["index"])
    gaps = sum(abs((b - a) - 1 / fps) > 0.002 for a, b in zip(pts, pts[1:]))
    drift = float(streams["audio"]["duration"]) - float(streams["video"]["duration"])
    out = {"frames": len(pts), "expected": frames, "gaps": gaps, "av_drift_ms": round(drift * 1000, 1),
           "ok": len(pts) == frames and not gaps and abs(drift) < max(0.05, 2 / fps)}
    if reference:
        a, b = frame_hashes(path), frame_hashes(reference)
        out["different_frames"] = sum(x != y for x, y in zip(a, b)) + abs(len(a) - len(b))
        out["ok"] = out["ok"] and not out["different_frames"]
    return out


def render_distributed(tl: dict, out: str | Path, root: Path, workers: int = 2, quality: str = "final",
                       mode: str = "", lease_s: float = 30.0, pool: list[Worker] | None = None,
                       stop_after: int | None = None) -> dict:
    """Gera os trechos nos workers, põe no cache do render e deixa `render()` montar a entrega como sempre.
    Só existe para a simulação: nenhuma operação do produto chama esta função."""
    tl = validate(tl)
    w, h = tl["width"], tl["height"]
    if quality == "preview":
        k = min(1.0, render.perf_mode(mode)["preview_h"] / max(w, h))
        w, h = round(w * k / 2) * 2, round(h * k / 2) * 2
    if not 1 <= (len(pool) if pool else workers) <= 2:
        raise OmniError("A simulação aceita 1 ou 2 workers.")
    cache = config().cache_dir / "segments"
    with heavy_slot(), tempfile.TemporaryDirectory(dir=config().cache_dir) as tmp:
        cache.mkdir(exist_ok=True, mode=0o700)
        tasks, blobs = plan(tl, w, h, quality)
        missing = list({t.id: t for t in tasks if not (cache / f"{t.segment}.mp4").is_file()}.values())
        coord = Coordinator(root, lease_s)
        coord.submit(missing)
        pool = pool or [Worker(f"w{n}", Path(tmp) / f"w{n}") for n in range(workers)]
        coord.run(missing, blobs, pool, stop_after=stop_after)
        for t in tasks:  # na ordem da timeline, não na de chegada
            target = cache / f"{t.segment}.mp4"
            with file_lock(cache / f"{t.segment[:2]}.lock"):
                if not target.is_file():
                    shutil.copyfile(coord.artifact(t.id), target.with_suffix(".part"))
                    os.replace(target.with_suffix(".part"), target)
        result = render.render(tl, out, quality, mode)
        for t in missing:
            coord.artifact(t.id).unlink(missing_ok=True)
    return result | {"distributed": {"tasks": len(missing), "bytes_to_workers": sum(x.copied for x in pool),
                                     "bytes_from_workers": coord.returned}}


if __name__ == "__main__":
    execute(Path(sys.argv[1]).resolve())
