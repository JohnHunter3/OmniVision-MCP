"""Highlights de gravações: eventos baratos, contexto antes/depois e montagem revisável.

Sinais: marcador manual (lista, arquivo ou capítulos do contêiner), mudança visual, salto de volume e termos
falados (transcrição só das janelas candidatas). Áudio sozinho é candidato, não highlight. Vídeo e áudio são
lidos em blocos por um pipe do ffmpeg; na memória ficam só uma janela curta de quadros e um nível a cada 0,25 s.
Só arquivos já gravados: nada é capturado e não há conexão com o OBS.
"""

from __future__ import annotations

import base64
import contextlib
import json
import math
import re
import subprocess
import time
from collections import deque
from collections.abc import Iterator
from pathlib import Path

import numpy as np

from . import host, projects, timeline
from .core import (OmniError, cached, content_id, digest, ffmpeg_input, file_lock, report, run, safe_path, tool,
                   work_dir, write_atomic)
from .memory import fold
from .media import get_metadata

FPS, SIZE = 4, (32, 18)          # amostragem visual
RATE, HOP = 8000, 2000           # áudio: um nível a cada 0,25 s
BASE = 30                        # segundos da linha de base móvel
WEIGHT = {"manual": 10, "term": 3, "visual": 2, "audio": 1}
STRONG = ("manual", "term", "visual")


def _blocks(path: Path, args: list[str], item: int, per_block: int) -> Iterator[bytes]:
    """Saída do ffmpeg em blocos de itens inteiros; o processo morre se a tarefa for cancelada."""
    cmd = [tool("ffmpeg"), "-v", "error", "-nostdin", *ffmpeg_input(path), *args, "pipe:1"]
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, **host.own_group())
    try:
        while chunk := proc.stdout.read(item * per_block):
            if whole := len(chunk) // item * item:
                yield chunk[:whole]
        if proc.wait():
            raise OmniError(f"ffmpeg não conseguiu decodificar {path.name}.")
    finally:
        host.kill_tree(proc)
        proc.stdout.close()


def _visual(path: Path, total: float) -> list[dict]:
    """Mudanças visuais acima da linha de base recente, com a assinatura do trecho (para achar repetições)."""
    w, h = SIZE
    ring: deque = deque(maxlen=FPS)             # 1 s anterior
    base: deque = deque(maxlen=BASE * FPS)
    events: list[dict] = []
    open_sigs: list[tuple[dict, list]] = []     # eventos esperando os 3 s posteriores
    prev, i, last = None, 0, -10.0
    args = ["-map", "0:v:0", "-vf", f"fps={FPS}:start_time=0,scale={w}:{h},format=gray", "-f", "rawvideo"]
    for block in _blocks(path, args, w * h, FPS * 60):
        report(min(0.6, 0.6 * i / FPS / max(total, 1)), "mudança visual")
        for frame in np.frombuffer(block, np.uint8).reshape(-1, h, w):
            frame = frame.copy()
            t = i / FPS
            diff = 0.0 if prev is None else float(np.abs(frame.astype(np.int16) - prev).mean())
            for item in list(open_sigs):
                item[1].append(frame)
                if len(item[1]) >= 4 * FPS:
                    _sign(*item)
                    open_sigs.remove(item)
            med = float(np.median(base)) if base else 0.0
            mad = float(np.median(np.abs(np.array(base) - med))) if base else 0.0
            if diff > max(12.0, med + 6 * mad) and t - last >= 1.0:
                events.append({"t": round(t, 3), "type": "visual", "value": round(diff, 1)})
                open_sigs.append((events[-1], [*ring, frame]))
                last = t
            base.append(diff)
            ring.append(frame)
            prev = frame.astype(np.int16)
            i += 1
    for item in open_sigs:
        _sign(*item)
    return events


def _sign(event: dict, frames: list) -> None:
    event["sig"] = base64.b64encode(np.stack(frames)[:, ::2, ::2].tobytes()).decode()


def _audio(path: Path, total: float) -> tuple[list[dict], list[float]]:
    base: deque = deque(maxlen=BASE * RATE // HOP)
    events, levels, last, i, above = [], [], -10.0, 0, False
    args = ["-map", "0:a:0", "-af", "aresample=async=1:first_pts=0", "-ac", "1", "-ar", str(RATE), "-f", "f32le"]
    for block in _blocks(path, args, HOP * 4, 240):
        report(min(0.9, 0.6 + 0.3 * i * HOP / RATE / max(total, 1)), "variação sonora")
        x = np.nan_to_num(np.frombuffer(block, np.float32)).reshape(-1, HOP)
        for db in 20 * np.log10(np.maximum(np.sqrt((x.astype(np.float64) ** 2).mean(axis=1)), 1e-6)):
            t = i * HOP / RATE
            floor = float(np.median(base)) if len(base) >= 4 else -60.0
            was, above = above, bool(db > max(-35.0, floor + 10))
            if above and not was and t - last >= 1.0:
                events.append({"t": round(t, 3), "type": "audio", "value": round(float(db - floor), 1)})
                last = t
            base.append(db)
            levels.append(round(float(db), 1))
            i += 1
    return events, levels


def _signals(path: Path, total: float, has_audio: bool) -> dict:
    began = time.monotonic()
    events = _visual(path, total)
    levels: list[float] = []
    if has_audio:
        audio, levels = _audio(path, total)
        events += audio
    return {"events": events, "levels": levels, "seconds": round(time.monotonic() - began, 3)}


def _clock(value) -> float:
    """Segundos, MM:SS ou HH:MM:SS(.ms)."""
    try:
        t = 0.0
        for part in str(value).strip().replace(",", ".").split(":"):
            t = t * 60 + float(part)
    except ValueError as exc:
        raise OmniError(f"Instante de marcador inválido: {value!r}") from exc
    if not math.isfinite(t) or t < 0:
        raise OmniError(f"Instante de marcador inválido: {value!r}")
    return t


def _markers(markers, path: Path, chapters: bool) -> list[dict]:
    """Marcadores como lista, arquivo (.txt/.csv com `instante nome` por linha, ou .json) e capítulos."""
    items = markers or []
    if isinstance(items, str):
        f = safe_path(items, {".txt", ".csv", ".json"})
        if f.stat().st_size > 1_000_000:
            raise OmniError("Arquivo de marcadores grande demais (máximo 1 MB).")
        text = f.read_text(encoding="utf-8-sig", errors="replace")
        if f.suffix.lower() == ".json":
            try:
                items = json.loads(text)
            except ValueError as exc:
                raise OmniError("JSON de marcadores inválido.") from exc
        else:
            items = []
            for line in text.splitlines():
                m = re.match(r"\s*([\d:.]+)[\s,;-]*(.*)", line)
                if m:
                    items.append({"t": m[1], "name": m[2].strip()})
    if not isinstance(items, list):
        raise OmniError("markers deve ser uma lista ou o caminho de um arquivo de marcadores.")
    out = []
    for m in items:
        m = m if isinstance(m, dict) else {"t": m}
        out.append({"t": _clock(m.get("t")), "type": "manual", "name": str(m.get("name", ""))[:80]})
    if chapters:
        r = run([tool("ffprobe"), "-v", "error", "-show_chapters", "-of", "json", *ffmpeg_input(path)])
        for c in json.loads(r.stdout or b"{}").get("chapters", []):
            if (t := float(c.get("start_time", 0))) > 0:  # o capítulo em 0 é só o começo do arquivo
                out.append({"t": t, "type": "manual", "name": str(c.get("tags", {}).get("title", ""))[:80]})
    return out


def _terms(path: Path, terms: list[str], spans: list[list[float]], budget: float, lost: list[str]) -> list[dict]:
    from .transcribe import transcribe
    want = {fold(t).strip(): t for t in terms if str(t).strip()}
    merged: list[list[float]] = []
    for a, b in sorted(spans):
        if merged and a <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], b)
        else:
            merged.append([a, b])
    found, used = [], 0.0
    for a, b in merged:
        if used + b - a > budget:
            lost.append(f"termos não procurados em {a:.1f}–{b:.1f} s (orçamento de transcrição)")
            continue
        used += b - a
        try:
            words = [w for s in transcribe(str(path), start=a, end=b)["segments"] for w in s["words"]]
        except OmniError as exc:
            report(0.95, "termos indisponíveis")  # um cancelamento continua valendo aqui
            lost.append(f"termos não procurados: {exc}")
            break
        clean = [re.sub(r"[^\w ]", "", fold(w["w"])).strip() for w in words]
        for term, label in want.items():
            n = len(term.split())
            for i in range(len(clean) - n + 1):
                if " ".join(clean[i:i + n]) == " ".join(term.split()):
                    found.append({"t": round(words[i]["start"], 3), "type": "term", "name": label})
    return found


def _clips(events: list[dict], total: float, before: float, after: float, longest: float) -> tuple[list, list]:
    """Agrupa eventos em trechos que nunca se sobrepõem. Áudio sozinho volta como candidato."""
    clips: list[dict] = []
    for e in sorted((e for e in events if e["type"] in STRONG), key=lambda e: e["t"]):
        a, b = max(0.0, e["t"] - before), min(total, e["t"] + after)
        last = clips[-1] if clips else None
        if last and e["t"] <= last["out"] and b - last["in"] > longest:
            b = max(last["out"], e["t"])  # já coberto: não estica além do limite
        if last and (e["t"] <= last["out"] or (a <= last["out"] and b - last["in"] <= longest)):
            last["out"] = max(last["out"], b)
            last["events"].append(e)
        else:
            a = max(a, last["out"]) if last else a
            clips.append({"in": a, "out": b, "events": [e]})
    loose = []
    for e in (e for e in events if e["type"] not in STRONG):
        home = next((c for c in clips if c["in"] <= e["t"] <= c["out"]), None)
        (home["events"] if home else loose).append(e)
    for c in clips:
        c["events"].sort(key=lambda e: e["t"])
        c["score"] = sum(WEIGHT[k] for k in {e["type"] for e in c["events"]})
        c["manual"] = any(e["type"] == "manual" for e in c["events"])
    return clips, loose


def _same(a: dict, b: dict, levels: list[float]) -> bool:
    """Repetição literal: quadros e níveis de som quase idênticos por 4 s (um instante parecido não basta)."""
    x = np.frombuffer(base64.b64decode(a["sig"]), np.uint8).astype(np.int16)
    y = np.frombuffer(base64.b64decode(b["sig"]), np.uint8).astype(np.int16)
    frame = SIZE[0] // 2 * (SIZE[1] // 2)
    if len(x) != len(y) or not any(
            np.abs(x[max(0, s) * frame:len(x) + min(0, s) * frame]
                   - y[max(0, -s) * frame:len(y) + min(0, -s) * frame]).mean() < 2.5 for s in (0, -1, 1)):
        return False
    step = HOP / RATE
    u, v = (np.array(levels[max(0, int((e["t"] - 1) / step)):int((e["t"] + 3) / step)]) for e in (a, b))
    n = min(len(u), len(v))
    return not levels or (n > 0 and any(
        np.abs(np.maximum(u[max(0, s):n + min(0, s)], -60) - np.maximum(v[max(0, -s):n + min(0, -s)], -60)).mean() < 3
        for s in (0, -1, 1)))


def _repeats(clips: list[dict], levels: list[float]) -> tuple[list, list]:
    kept, repeated = [], []
    for c in clips:
        sigs = [e for e in c["events"] if "sig" in e]
        twin = None
        if sigs and not c["manual"] and not any(e["type"] == "term" for e in c["events"]):
            twin = next((k for k in kept if any(_same(sigs[0], e, levels) for e in k["events"] if "sig" in e)), None)
        if twin:
            repeated.append((c, twin))
        else:
            kept.append(c)
    return kept, repeated


def _public(c: dict, sha: str) -> dict:
    why = [{k: e[k] for k in ("t", "type", "value", "name") if e.get(k) not in (None, "")} for e in c["events"]]
    key = next((e for e in c["events"] if e["type"] in STRONG), c["events"][0])
    return {"id": "h-" + digest([sha, round(key["t"])]), "in": round(c["in"], 3), "out": round(c["out"], 3),
            "score": c.get("score", 1), "manual": c.get("manual", False), "why": why}


def find_highlights(path: str, markers: list | str | None = None, terms: list[str] | None = None,
                    before: float = 8.0, after: float = 5.0, max_clip: float = 60.0, max_clips: int = 0,
                    order: str = "time", reject: list[str] | None = None, restore: list[str] | None = None,
                    project: str = "", chapters: bool = False, repeated: bool = False,
                    max_transcribe: float = 600.0) -> dict:
    """Acha highlights numa gravação e monta uma timeline revisável (marcadores, visual, som, termos)."""
    p = safe_path(path)
    meta = get_metadata(str(p))
    video = meta.get("video")
    total = float(meta.get("duration_s") or 0)
    if not video or total <= 0:
        raise OmniError("Highlights precisa de um arquivo com trilha de vídeo e duração.")
    if not (0 <= before <= 120 and 0 < after <= 120 and before + after <= max_clip <= 600):
        raise OmniError("Use before 0–120, after 0–120 e max_clip entre before+after e 600 (segundos).")
    if order not in ("time", "relevance") or max_clips < 0:
        raise OmniError("order deve ser time ou relevance; max_clips não pode ser negativo.")
    store = projects.folder(project) / "highlights.json" if project else None
    began = time.monotonic()
    sha = content_id(p)
    has_audio = bool(meta.get("audio_tracks"))
    signals, hit = cached(p, "highlights", {"v": 2}, lambda _a: _signals(p, total, has_audio))

    lost: list[str] = []
    manual = _markers(markers, p, chapters)
    if outside := [m["t"] for m in manual if m["t"] > total]:
        lost.append(f"marcadores além do fim da mídia: {', '.join(f'{t:.1f}' for t in outside)}")
    events = [m for m in manual if m["t"] <= total] + signals["events"]
    clips, loose = _clips(events, total, before, after, max_clip)
    if terms:
        spans = [[c["in"], c["out"]] for c in clips]
        spans += [[max(0.0, e["t"] - before), min(total, e["t"] + after)] for e in loose]
        said = _terms(p, terms, spans, max_transcribe, lost)
        clips, loose = _clips(events + said, total, before, after, max_clip)

    # cancelados: guardados no projeto, por instante, para sobreviver a parâmetros e retomadas diferentes
    with file_lock(store.with_suffix(".lock")) if store else contextlib.nullcontext():
        saved: list[dict] = []
        if store and store.is_file():
            try:
                saved = json.loads(store.read_text(encoding="utf-8"))["rejected"]
            except (ValueError, KeyError) as exc:
                raise OmniError("highlights.json do projeto está ilegível; nada foi alterado.") from exc
        saved = [r for r in saved if not (r["sha"] == sha and r["id"] in (restore or []))]
        known = {_public(c, sha)["id"]: c for c in clips}
        gone = {r["id"] for r in saved if r["sha"] == sha}
        for cid in reject or []:
            if cid in known:
                times = [e["t"] for e in known[cid]["events"] if e["type"] in STRONG]
                if not known[cid]["manual"]:  # a repetição de um cancelado não volta no lugar dele
                    sigs = [e for e in known[cid]["events"] if "sig" in e][:1]
                    for c in clips:
                        if c is not known[cid] and not c["manual"] and any(
                                _same(sigs[0], e, signals["levels"]) for e in c["events"] if sigs and "sig" in e):
                            times += [e["t"] for e in c["events"] if e["type"] in STRONG]
                saved.append({"sha": sha, "id": cid, "times": times})
            elif cid not in gone:
                raise OmniError(f"Highlight desconhecido: {cid}. Use os ids devolvidos com os mesmos parâmetros.")
        if store:
            write_atomic(store, json.dumps({"rejected": saved}))
    dead = [t for r in saved if r["sha"] == sha for t in r["times"]]
    if dead:  # o evento sai; o resto do grupo é reagrupado
        alive = [e for c in clips for e in c["events"]] + loose
        alive = [e for e in alive if e["type"] not in STRONG or all(abs(e["t"] - t) > 0.5 for t in dead)]
        clips, loose = _clips(alive, total, before, after, max_clip)

    clips, twins = _repeats(clips, signals["levels"]) if not repeated else (clips, [])
    if max_clips and len(clips) > max_clips:
        fixed = [c for c in clips if c["manual"]]
        rest = sorted((c for c in clips if not c["manual"]), key=lambda c: (-c["score"], c["in"]))
        chosen = fixed + rest[:max(0, max_clips - len(fixed))]
        lost.append(f"{len(clips) - len(chosen)} trechos fora do limite max_clips")
        clips = chosen
    clips.sort(key=(lambda c: (-c["score"], c["in"])) if order == "relevance" else (lambda c: c["in"]))
    public = [_public(c, sha) for c in clips]

    out: dict = {
        "source": {"sha": sha, "duration_s": total, "audio": has_audio},
        "highlights": public,
        "duplicates": [{"in": round(c["in"], 3), "out": round(c["out"], 3), "of": _public(k, sha)["id"]}
                       for c, k in twins],
        "audio_only_candidates": [e["t"] for e in loose],
        "skipped": lost,
    }
    if public:
        fps = min(60.0, max(1.0, video.get("fps_avg") or 30.0))
        tl = {"name": f"highlights {p.stem}"[:120], "fps": round(fps, 3),
              "width": min(4096, max(64, video["width"])), "height": min(4096, max(64, video["height"])),
              "video": [{"id": h["id"], "src": str(p), "in": h["in"], "out": h["out"],
                         "note": ", ".join(sorted({w["type"] for w in h["why"]}))} for h in public],
              "meta": {"origin": "find_highlights", "source_sha": sha}}
        tl = timeline.validate(tl)
        for h, pos in zip(public, timeline.layout(tl)):
            for w in h["why"]:
                if w["type"] != "audio":
                    at = pos["start"] / tl["fps"] + max(0.0, min(w["t"], h["out"]) - h["in"])
                    tl["markers"].append({"t": round(at, 3), "name": w.get("name") or w["type"]})
        out["montage_s"] = round(timeline.duration(tl), 3)
        file = work_dir(sha) / f"highlights-{digest(tl)}.json"
        write_atomic(file, json.dumps(tl, ensure_ascii=False, indent=1))
        out["timeline_file"] = str(file)
        if project:
            out["saved"] = projects.save_timeline(project, tl, "highlights")
    spent = signals["seconds"] if hit else time.monotonic() - began
    out["cost"] = {"cached": hit, "signals_s": signals["seconds"], "call_s": round(time.monotonic() - began, 3),
                   "seconds_per_media_hour": round(spent / total * 3600, 1)}
    report(1.0, "highlights prontos")
    return out
