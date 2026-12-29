"""Orquestração: modos de análise, linha do tempo unificada, busca e inspeção."""

from __future__ import annotations

import json
import re
import time
import unicodedata

from . import audio, music, ocr, transcribe, video, vision
from .core import (IMAGE_EXT, Job, OmniError, cached, content_id, current_job, db, digest,
                   ffmpeg_input, log, ram_available_mb, run, safe_path, tool)
from .media import fmt_time, get_metadata, parse_time
from .models import path_of

MODES = ("auto", "quick", "standard", "deep", "forensic")


def choose_mode(meta: dict, request: str) -> tuple[str, str]:
    req = request.lower()
    duration = meta.get("duration_s", 0.0)
    if any(k in req for k in ("forense", "forensic", "integridade", "adultera", "frame a frame")):
        return "forensic", "pedido menciona inspeção técnica"
    if any(k in req for k in ("rápid", "rapid", "quick", "metadado", "resolução", "duração", "codec")):
        return "quick", "pedido simples/técnico"
    if any(k in req for k in ("detalhad", "profund", "objeto", "músic", "music", "instrument", "bpm",
                              "estilo de edi", "completa", "deep", "movimento", "batida")):
        mode, why = "deep", "pedido exige análise visual/musical aprofundada"
    elif duration > 1800:
        mode, why = "quick", "vídeo com mais de 30 min; peça trechos específicos"
    else:
        mode, why = "standard", "duração e pedido comuns"
    if mode == "deep" and (ram_available_mb() < 1200 or duration > 900):
        mode, why = "standard", "recursos/duração não comportam o modo deep"
    return mode, why


def _events(res: dict) -> list[dict]:
    ev: list[dict] = []

    def add(kind, t, end=None, text="", **extra):
        ev.append({"t": round(float(t), 3), "end": round(float(end if end is not None else t), 3),
                   "type": kind, "text": text} | {k: v for k, v in extra.items() if v is not None})

    sc = res.get("scenes") or {}
    for s in sc.get("scenes", []):
        add("cena", s["start"], s["end"], f"cena {s['index']} (movimento {s['motion_level']})",
            key_time=s["key_time"], scene=s["index"])
    for c in sc.get("cuts", []):
        add("corte", c["time"], confidence=c["confidence"], text="corte")
    for tr in sc.get("transitions", []):
        add("transicao", tr["start"], tr["end"], tr["type"], confidence=tr["confidence"])
    for b in sc.get("black", []):
        add("tela_preta", b["start"], b["end"], "tela preta")
    for f in sc.get("frozen", []):
        add("imagem_parada", f["start"], f["end"], "imagem congelada ou estática")
    for s in (res.get("transcript") or {}).get("segments", []):
        add("fala", s["start"], s["end"], s["text"], confidence=s["confidence"],
            uncertain=s["uncertain"] or None)
    for x in (res.get("ocr") or {}).get("texts", []):
        add("texto", x["start"], x["end"], x["text"], confidence=x["confidence"], bbox=x["bbox"],
            tags=x.get("tags") or None)
    for s in res.get("captions") or []:
        add("legenda", s["start"], s["end"], s["text"])
    a = res.get("audio") or {}
    for s in a.get("silences", []):
        add("silencio", s["start"], s["end"], "silêncio")
    for c in (a.get("clipping") or {}).get("regions", []):
        add("clipping", c["start"], c["end"], "clipping")
    for j in a.get("volume_jumps", []):
        add("salto_volume", j["time"], text=f"mudança brusca {j['change_db']:+} dB")
    prev = None
    for w in (res.get("sounds") or {}).get("windows", []):
        labels = ", ".join(e["label"] for e in w["events"][:4])
        if not labels:
            prev = None
            continue
        if prev and prev["text"] == labels:
            prev["end"] = w["end"]
        else:
            add("som", w["start"], w["end"], labels, confidence=w["events"][0]["p"])
            prev = ev[-1]
    m = res.get("music") or {}
    for s in m.get("structure", []):
        add("secao_musical", s["start"], s["end"], s.get("role_guess") or f"seção {s['label']}")
    for t in m.get("downbeats_s", []):
        add("downbeat", t, text="downbeat")
    for f in (res.get("objects") or {}).get("frames", []):
        if f["objects"]:
            names = [o["label"] for o in f["objects"]]
            add("objetos", f["time_s"], text=", ".join(f"{n}×{names.count(n)}" for n in dict.fromkeys(names)))
    for s in (res.get("camera") or {}).get("segments", []):
        if s["motion"] != "estática":
            add("camera", s["start"], s["end"], s["motion"])
    return sorted(ev, key=lambda e: (e["t"], e["type"]))


# memória aproximada (MB) de cada etapa com modelo, para respeitar max_memory
STAGE_MB = {"transcript": 900, "ocr": 700, "music": 900, "objects": 500, "sounds": 250}


def read_captions(path: str) -> list[dict]:
    """Legendas de um arquivo .srt/.vtt/.ass ou da primeira trilha embutida."""
    p = safe_path(path)
    r = run([tool("ffmpeg"), "-v", "error", "-nostdin", *ffmpeg_input(p), "-map", "0:s:0", "-f", "srt",
             "pipe:1"], timeout=300)
    cues = []
    for block in re.split(r"\n\s*\n", r.stdout.decode("utf-8", errors="replace").replace("\r", "")):
        m = re.search(r"([\d:,]+) --> ([\d:,]+)\n(.*)", block, re.S)
        if m:
            text = re.sub(r"<[^>]+>|\{[^}]*\}", "", m.group(3)).replace("\n", " ").strip()
            cues.append({"start": parse_time(m.group(1)), "end": parse_time(m.group(2)), "text": text})
    return cues


def cuts_on_beats(cuts: list[dict], beats: list[float], tolerance: float = 0.1) -> dict:
    if not cuts or not beats:
        return {"available": False}
    hits = [c["time"] for c in cuts if min(abs(c["time"] - b) for b in beats) <= tolerance]
    return {"available": True, "cuts": len(cuts), "on_beat": len(hits),
            "ratio": round(len(hits) / len(cuts), 2), "tolerance_s": tolerance, "times_on_beat": hits[:30]}


def _run(path: str, mode: str, start: float, end: float | None, max_frames: int, language: str | None,
         max_memory_mb: int | None) -> dict:
    meta = get_metadata(path, full_check=mode == "forensic")
    res: dict = {"metadata": meta}
    warnings: list[str] = []
    has_video = meta["type"] == "video"
    has_audio = bool(meta["audio_tracks"])
    duration = meta.get("duration_s", 0.0)

    def stage(key: str, fn, model: str | None = None):
        current_job.get().check()
        if model and not path_of(model):
            warnings.append(f"{key}: modelo {model} não instalado")
            return
        need = STAGE_MB.get(key, 0)
        if need and ((max_memory_mb and need > max_memory_mb) or ram_available_mb() < need // 3):
            warnings.append(f"{key}: pulado por limite de memória (precisa de ~{need} MB)")
            return
        t0 = time.monotonic()
        try:
            res[key] = fn()
        except OmniError as exc:
            if current_job.get().cancel.is_set() or "Tempo máximo" in str(exc):
                raise
            warnings.append(f"{key}: {exc}")
        except Exception as exc:  # uma etapa com defeito não derruba a análise inteira
            log().exception("etapa %s", key)
            warnings.append(f"{key}: erro interno ({type(exc).__name__}: {str(exc)[:160]})")
        res.setdefault("timings_s", {})[key] = round(time.monotonic() - t0, 2)

    if meta["type"] == "image":
        stage("ocr", lambda: ocr.extract_text_timeline(path))
        stage("quality", lambda: vision.analyze_visual_quality(path, 1))
        stage("colors", lambda: vision.analyze_colors(path, 1))
        stage("objects", lambda: vision.detect_objects(path, 1), "yolox-s")
    if has_video:
        if mode == "quick" and duration > 600:
            times = video.sample_times(path, max_frames, start, end)
            res["keyframes_s"] = times
        else:
            stage("scenes", lambda: video.detect_scenes(path, start=start, end=end))
            if "scenes" in res:
                res["keyframes_s"] = video.select_keyframes(res["scenes"]["scenes"], max_frames, duration)
        res.setdefault("keyframes_s", video.sample_times(path, max_frames, start, end))
        if mode != "quick":
            stage("ocr", lambda: ocr.extract_text_timeline(
                path, interval=0.5 if mode == "forensic" else 1.0,
                max_frames=240 if mode in ("deep", "forensic") else 90, start=start, end=end))
            stage("quality", lambda: vision.analyze_visual_quality(path, 6, start, end))
        if mode in ("deep", "forensic"):
            stage("objects", lambda: vision.detect_objects(path, min(max_frames, 16), start, end), "yolox-s")
            stage("camera", lambda: video.camera_motion(path, start, end))
            stage("colors", lambda: vision.analyze_colors(path, 6, start, end))
    if has_audio:
        stage("audio", lambda: audio.analyze_audio(path, start, end))
        if mode != "quick":
            stage("transcript", lambda: transcribe.transcribe(path, language, start, end))
            stage("sounds", lambda: audio.classify_audio(path), "audio-tagger")
        if mode == "deep" and (res.get("sounds") or {}).get("music_present", True):
            stage("music", lambda: music.analyze_music(path))
    if meta.get("subtitle_tracks"):
        stage("captions", lambda: read_captions(path))
    if "music" in res and "scenes" in res:
        res["edit_sync"] = cuts_on_beats(res["scenes"]["cuts"], res["music"].get("beats_s", []))
    res["warnings"] = warnings
    return res


def _clip(text: str, n: int) -> str:
    return text if len(text) <= n else text[: n - 1] + "…"


def summarize(data: dict, max_output_tokens: int = 1800) -> dict:
    """Resumo compacto; o detalhe fica disponível por analysis_id."""
    res, meta = data["results"], data["results"]["metadata"]
    v = meta.get("video") or {}
    out: dict = {"analysis_id": data["analysis_id"], "file": meta["file"], "mode": data["mode"],
                 "mode_reason": data["mode_reason"],
                 "media": {k: x for k, x in {
                     "type": meta["type"], "duration_s": meta.get("duration_s"),
                     "resolution": f"{v.get('width')}x{v.get('height')}" if v else None,
                     "orientation": v.get("orientation"), "fps": v.get("fps_avg"),
                     "vfr": (v.get("frame_timing") or {}).get("variable"), "video_codec": v.get("codec"),
                     "audio": [f"{a.get('codec')} {a.get('sample_rate')}Hz {a.get('channels')}ch"
                               for a in meta["audio_tracks"]],
                     "integrity_ok": meta["integrity"]["ok"]}.items() if x is not None}}
    budget = max(1200, max_output_tokens * 4)
    if sc := res.get("scenes"):
        out["visual"] = {"scenes": len(sc["scenes"]), "cuts": len(sc["cuts"]),
                         "cuts_per_minute": sc["cuts_per_minute"],
                         "cut_times_s": [c["time"] for c in sc["cuts"]][:30],
                         "transitions": sc["transitions"][:10], "black": sc["black"][:6],
                         "frozen": sc["frozen"][:6]}
    if "keyframes_s" in res:
        out["keyframes_s"] = res["keyframes_s"]
    if tr := res.get("transcript"):
        out["speech"] = {"language": tr.get("language"), "text": _clip(tr.get("text", ""), budget // 3),
                         "uncertain_segments": sum(s["uncertain"] for s in tr["segments"])}
        if tr.get("note"):
            out["speech"]["note"] = tr["note"]
    if caps := res.get("captions"):
        out["captions"] = {"cues": len(caps), "text": _clip(" ".join(c["text"] for c in caps), budget // 5)}
    if o := res.get("ocr"):
        out["on_screen_text"] = [f"{fmt_time(x['start'])[3:]}-{fmt_time(x['end'])[3:]} {_clip(x['text'], 90)}"
                                 for x in o["texts"]][:25]
        out["text_count"] = len(o["texts"])
    if a := res.get("audio"):
        out["audio"] = {"lufs": a["loudness_full_file"].get("integrated_lufs"),
                        "true_peak_dbtp": a["loudness_full_file"].get("true_peak_dbtp"),
                        "silences": len(a["silences"]), "issues": a["issues"]}
    if s := res.get("sounds"):
        out.setdefault("audio", {}).update(
            speech_present=s["speech_present"], music_present=s["music_present"],
            sounds=[f"{x['label']} ({x['max_p']})" for x in s["top_labels"][:6]])
    if m := res.get("music"):
        out["music"] = {"bpm": m["tempo"].get("bpm"), "key": m["key"]["key"],
                        "key_confidence": m["key"]["confidence"],
                        "sections": [f"{x['start']}-{x['end']} {x.get('role_guess') or x['label']}"
                                     for x in m["structure"]]}
    for k in ("edit_sync", "warnings"):
        if res.get(k):
            out[k] = res[k]
    if ob := res.get("objects"):
        out["objects"] = {k: x["max_simultaneous"] for k, x in ob["summary"].items()}
    if cam := res.get("camera"):
        out["camera"] = {"stability": cam["stability"],
                         "moves": sorted({x["motion"] for x in cam["segments"]})}
    if q := res.get("quality"):
        out["quality"] = q["average"] | {"issues": q["issues"]}
    out["limits"] = ("Medições são objetivas; transcrição, rótulos e música são estimativas. "
                     "Para interpretar imagens, peça extract_frames; para detalhe, get_timeline/inspect_moment.")
    return out


def analyze(path: str, mode: str = "auto", request: str = "", start_time=None, end_time=None,
            max_frames: int = 12, language: str | None = None, max_processing_time: float | None = None,
            max_memory_mb: int | None = None) -> dict:
    if mode not in MODES:
        raise OmniError(f"Modo inválido. Use: {', '.join(MODES)}")
    p = safe_path(path)
    start, end = parse_time(start_time) or 0.0, parse_time(end_time)
    if end is not None and end <= start:
        raise OmniError("end_time deve ser maior que start_time.")
    meta = get_metadata(str(p))
    chosen, why = choose_mode(meta, request) if mode == "auto" else (mode, "modo solicitado")
    max_frames = max(1, min(int(max_frames), 48))
    params = {"mode": chosen, "s": start, "e": end, "n": max_frames, "lang": language, "latin": ocr.latin_model() is not None}
    job = current_job.get()
    token = None
    if max_processing_time:
        token = current_job.set(Job(deadline=time.monotonic() + max_processing_time, cancel=job.cancel))
    try:
        res, hit = cached(p, "analysis", params, lambda _a: _run(
            str(p), chosen, start, end, max_frames, language, max_memory_mb),
            keep=lambda r: not r.get("warnings"))
    finally:
        if token:
            current_job.reset(token)
    sha = content_id(p)
    aid = "ov_" + digest([sha, params])
    data = {"analysis_id": aid, "mode": chosen, "mode_reason": why, "path": str(p), "params": params,
            "results": res, "events": _events(res)}
    with db() as con:
        con.execute("INSERT OR REPLACE INTO analyses VALUES(?,?,?,?,?)",
                    (aid, sha, str(p), json.dumps(data, ensure_ascii=False), time.time()))
    data["cached"] = hit
    return data


def load(ref: str) -> dict:
    """Aceita analysis_id ou caminho do arquivo."""
    if ref.startswith("ov_"):
        with db() as con:
            row = con.execute("SELECT data, sha, path FROM analyses WHERE id=?", (ref,)).fetchone()
        if not row:
            raise OmniError(f"Análise {ref} não encontrada (cache limpo?). Analise o arquivo de novo.")
        data = json.loads(row[0])
        if content_id(safe_path(row[2])) != row[1]:
            raise OmniError("O arquivo mudou desde essa análise; analise novamente.")
        return data
    return analyze(ref)


def timeline(ref: str, start_time=None, end_time=None, types: list[str] | None = None,
             page: int = 1, page_size: int = 60) -> dict:
    data = load(ref)
    start, end = parse_time(start_time) or 0.0, parse_time(end_time)
    wanted = set(types or [])
    events = [e for e in data["events"] if e["end"] >= start and (end is None or e["t"] <= end)
              and (e["type"] in wanted if wanted else e["type"] != "downbeat")]
    page_size = max(1, min(page_size, 300))
    pages = max(1, -(-len(events) // page_size))
    chunk = events[(max(1, page) - 1) * page_size: max(1, page) * page_size]
    return {"analysis_id": data["analysis_id"], "page": page, "pages": pages, "total": len(events),
            "events": chunk}


def _fold(text: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFKD", text.lower()) if not unicodedata.combining(c))


def search(ref: str, query: str, types: list[str] | None = None, limit: int = 30) -> dict:
    data = load(ref)
    terms = _fold(query).split()
    if not terms:
        raise OmniError("Consulta vazia.")
    hits = []
    for e in data["events"]:
        if types and e["type"] not in types:
            continue
        hay = _fold(f"{e['type']} {e['text']} {' '.join(e.get('tags') or [])}")
        if all(t in hay for t in terms):
            hits.append(e)
    return {"analysis_id": data["analysis_id"], "query": query, "total": len(hits), "hits": hits[:limit]}


def inspect_moment(ref: str, time_s, window: float = 2.0) -> dict:
    data = load(ref)
    t = parse_time(time_s) or 0.0
    duration = data["results"]["metadata"].get("duration_s", 0.0)
    if duration and t > duration + 0.05:
        raise OmniError(f"Tempo além da duração ({duration}s).")
    window = max(0.1, min(window, 30.0))
    events = [e for e in data["events"] if e["end"] >= t - window / 2 and e["t"] <= t + window / 2]
    speech = next((e["text"] for e in events if e["type"] == "fala" and e["t"] <= t <= e["end"]), None)
    text = [e["text"] for e in events if e["type"] == "texto" and e["t"] - 0.5 <= t <= e["end"] + 0.5]
    frames = []
    if data["results"]["metadata"]["type"] == "video":
        frames = sorted({round(max(0.0, min(duration - 0.05, x)), 3) for x in
                         (t - window / 2, t, t + window / 2)})
    return {"analysis_id": data["analysis_id"], "time_s": t, "window_s": window, "speech_at_time": speech,
            "text_at_time": text, "events": events[:80], "suggested_frames_s": frames}


__all__ = ["MODES", "IMAGE_EXT", "analyze", "choose_mode", "cuts_on_beats", "inspect_moment", "load",
           "search", "summarize", "timeline"]
