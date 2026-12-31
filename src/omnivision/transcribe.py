"""Transcrição com whisper.cpp, legendas, idioma, pausas e falantes."""

from __future__ import annotations

import json
import os
import re
import time
from pathlib import Path

import numpy as np

from . import audio
from .core import (OmniError, cached, config, content_id, ffmpeg_input, gpu_usable, heavy_slot, log,
                   run, safe_path, tool, write_once)
from .media import audio_samples, get_metadata
from .models import find_whisper_model, path_of, require


def _stamp(t: float, sep: str) -> str:
    ms = int(round(t * 1000))
    h, ms = divmod(ms, 3_600_000)
    m, ms = divmod(ms, 60_000)
    s, ms = divmod(ms, 1000)
    return f"{h:02d}:{m:02d}:{s:02d}{sep}{ms:03d}"


def _words(tokens: list[dict]) -> list[dict]:
    words: list[dict] = []
    for tok in tokens:
        text = tok.get("text", "")
        if not text.strip() or text.startswith("[_"):
            continue
        a, b = tok["offsets"]["from"] / 1000, tok["offsets"]["to"] / 1000
        if words and not text.startswith(" "):
            words[-1]["w"] += text
            words[-1]["end"] = b
            words[-1]["p"] = min(words[-1]["p"], tok.get("p", 1.0))
        else:
            words.append({"w": text.strip(), "start": a, "end": b, "p": tok.get("p", 1.0)})
    for w in words:
        w["p"] = round(w["p"], 2)
    return words


def _system_language() -> str:
    code = (os.environ.get("LC_ALL") or os.environ.get("LC_MESSAGES") or os.environ.get("LANG") or "")[:2].lower()
    return code if re.fullmatch(r"[a-z]{2}", code) else ""


LONG_SILENCE = 3.0  # silêncio nas pontas acima disto é cortado antes do Whisper


def _speech_span(segments: list[dict], start: float, end: float | None) -> tuple[float, float | None]:
    """Onde começar e parar. O Whisper decide o idioma nos primeiros segundos: se forem silêncio, ele chuta e inventa."""
    inside = [s for s in segments if s["end"] > start and (end is None or s["start"] < end)]
    if not inside:
        return start, end
    first, last = min(s["start"] for s in inside), max(s["end"] for s in inside)
    begin = first - 0.5 if first - start > LONG_SILENCE else start
    stop = last + 0.5 if end is None or end - last > LONG_SILENCE else end
    return max(start, begin), stop if end is None else min(end, stop)


def transcribe(path: str, language: str | None = None, start: float = 0.0,
               end: float | None = None, force: bool = False) -> dict:
    p = safe_path(path)
    meta = get_metadata(str(p))
    if not meta["audio_tracks"]:
        raise OmniError("Arquivo sem trilha de áudio: não há o que transcrever.")
    model = find_whisper_model()
    if not model:
        raise OmniError("Modelo Whisper ausente. Rode: omnivision models install whisper-small")
    lang = (language or config().language).lower().split("-")[0]
    if not re.fullmatch(r"auto|[a-z]{2,3}", lang):
        raise OmniError("Idioma inválido (use auto, pt, en...).")

    def compute(art: Path) -> dict:
        empty = {"language": None, "segments": [], "text": "", "model": model.name}
        begin, stop, voiced = start, end, False
        if path_of("silero-vad") and not force:
            speech = audio.detect_speech(str(p))
            if not any(s["end"] > start and (end is None or s["start"] < end) for s in speech["segments"]):
                # evita alucinação do Whisper em silêncio/música
                return empty | {"note": "Nenhuma fala detectada (VAD); transcrição não executada."}
            begin, stop = _speech_span(speech["segments"], start, end)
            voiced = True
        wav = art / "audio.wav"
        cut = ["-ss", f"{begin:.3f}"] + (["-t", f"{stop - begin:.3f}"] if stop is not None else [])
        run([tool("ffmpeg"), "-v", "error", "-nostdin", "-y", *cut, *ffmpeg_input(p), "-vn", "-map",
             "0:a:0", "-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le", str(wav)])
        out = art / "whisper"
        def execute(code: str) -> tuple[dict, float]:
            """Roda o whisper e devolve (JSON, certeza da detecção de idioma)."""
            nonlocal device
            cmd = [tool("whisper-cli"), "-m", str(model), "-f", str(wav), "-l", code, "-ojf",
                   "-of", str(out), "-t", str(config().threads)]
            r = run(cmd + ([] if device == "gpu" else ["-ng"]), check=False)
            if r.returncode != 0 and device == "gpu":
                log().warning("whisper na GPU falhou: %s", r.stderr.decode(errors="replace").strip()[-200:])
                time.sleep(1.5)  # quase sempre é outro programa ocupando a GPU por um instante
                if gpu_usable():
                    r = run(cmd, check=False)
            if r.returncode != 0 and device == "gpu":
                log().warning("whisper na GPU falhou de novo; usando CPU")
                device = "cpu"
                r = run(cmd + ["-ng"], check=False)
            if r.returncode != 0:
                raise OmniError("whisper.cpp falhou: " + r.stderr.decode(errors="replace")[-300:])
            raw = json.loads(Path(f"{out}.json").read_bytes().decode("utf-8", errors="replace"))
            Path(f"{out}.json").unlink()
            m = re.search(rb"auto-detected language: \w+ \(p = ([\d.]+)\)", r.stderr)
            return raw, float(m.group(1)) if m else 1.0

        def spoken(raw: dict) -> list[dict]:
            """Só o que é fala: "[música]" e "(speaking in Portuguese)" são anotações do modelo."""
            return [s for s in raw.get("transcription", []) if s["text"].strip()
                    and not re.fullmatch(r"[\[(*♪].*[\])*♪]?", s["text"].strip())]

        def certainty(raw: dict) -> float:
            ps = [t.get("p", 0) for s in raw.get("transcription", []) for t in s.get("tokens", [])
                  if not t.get("text", "").startswith("[_")]
            return float(np.mean(ps)) if ps else 0.0

        with heavy_slot():
            device = "gpu" if gpu_usable() else "cpu"
            data, sure = execute(lang)
            home = _system_language()
            if lang == "auto" and sure < 0.7 and home and home != data.get("result", {}).get("language"):
                # detecção duvidosa: confere no idioma do sistema e fica com a versão mais segura
                other, _ = execute(home)
                if certainty(other) >= certainty(data):
                    data = other
            if lang == "auto" and voiced and not spoken(data):
                # há voz e nada foi transcrito: idioma errado. Tenta os outros e fica com a versão mais segura
                tried = {data.get("result", {}).get("language"), home}
                others = [execute(code)[0] for code in ("pt", "en", "es") if code not in tried]
                data = max([data, *others], key=lambda raw: (bool(spoken(raw)), certainty(raw)))
        wav.unlink()
        segments = []
        for s in spoken(data):
            text = s["text"].strip()
            toks = [t for t in s.get("tokens", []) if t.get("text", "").strip()
                    and not t["text"].startswith("[_")]
            conf = float(np.mean([t.get("p", 0) for t in toks])) if toks else 0.0
            words = _words(s.get("tokens", []))
            for w in words:
                w["start"], w["end"] = round(w["start"] + begin, 3), round(w["end"] + begin, 3)
            segments.append({"start": round(s["offsets"]["from"] / 1000 + begin, 3),
                             "end": round(s["offsets"]["to"] / 1000 + begin, 3), "text": text,
                             "confidence": round(conf, 2), "uncertain": conf < 0.55, "words": words})
        pauses = [{"start": a["end"], "end": b["start"]} for a, b in zip(segments, segments[1:])
                  if b["start"] - a["end"] > 0.6]
        return {"language": data.get("result", {}).get("language"), "segments": segments,
                "text": " ".join(s["text"] for s in segments), "pauses": pauses,
                "model": model.name, "device": device}

    params = {"lang": lang, "home": _system_language() if lang == "auto" else "", "s": start, "e": end, "m": model.name, "force": force}
    result, hit = cached(p, "transcript", params, compute)
    return result | {"cached": hit}


def detect_language(path: str) -> dict:
    p = safe_path(path)
    t = transcribe(str(p), "auto", 0.0, min(30.0, get_metadata(str(p)).get("duration_s", 30.0)))
    return {"language": t["language"], "sample": t["text"][:200], "note": t.get("note")}


def export_subtitles(path: str, fmt: str = "srt", language: str | None = None,
                     max_chars: int = 42) -> dict:
    p = safe_path(path)
    t = transcribe(str(p), language)
    if fmt not in ("srt", "vtt", "txt", "json"):
        raise OmniError("Formato deve ser srt, vtt, txt ou json.")
    cues = []
    for seg in t["segments"]:
        words = seg["words"] or [{"w": seg["text"], "start": seg["start"], "end": seg["end"]}]
        line: list[dict] = []
        for w in words:
            if line and len(" ".join(x["w"] for x in line + [w])) > max_chars:
                cues.append((line[0]["start"], line[-1]["end"], " ".join(x["w"] for x in line)))
                line = []
            line.append(w)
        if line:
            cues.append((line[0]["start"], line[-1]["end"], " ".join(x["w"] for x in line)))
    if fmt == "json":
        body = json.dumps({k: v for k, v in t.items() if k != "cached"}, ensure_ascii=False, indent=1)  # "cached" muda a cada chamada
    elif fmt == "txt":
        body = "\n".join(s["text"] for s in t["segments"]) + "\n"
    else:
        sep = "," if fmt == "srt" else "."
        blocks = [(f"{i}\n" if fmt == "srt" else "") + f"{_stamp(a, sep)} --> {_stamp(b, sep)}\n{x}\n"
                  for i, (a, b, x) in enumerate(cues, 1)]
        body = ("WEBVTT\n\n" if fmt == "vtt" else "") + "\n".join(blocks)
    # repetir não escreve de novo; um arquivo editado é mantido e o novo ganha outro nome
    out = write_once(audio.export_dir(p) / f"legendas_{t['language'] or 'und'}.{fmt}", body.encode("utf-8"))
    return {"path": str(out), "cues": len(cues), "language": t["language"]}


def align_transcript(path: str, text: str, language: str | None = None) -> dict:
    """Alinha um roteiro fornecido aos timestamps por palavra da transcrição."""
    from difflib import SequenceMatcher

    heard = [w for s in transcribe(path, language)["segments"] for w in s["words"]]
    script = text.split()
    norm = lambda x: re.sub(r"[^\w]", "", x.lower())
    matcher = SequenceMatcher(a=[norm(w) for w in script], b=[norm(w["w"]) for w in heard], autojunk=False)
    times: list[dict] = [{"w": w, "start": None, "end": None} for w in script]
    matched = 0
    for a, b, n in matcher.get_matching_blocks():
        for k in range(n):
            times[a + k].update(start=heard[b + k]["start"], end=heard[b + k]["end"])
            matched += 1
    return {"words": times, "matched_ratio": round(matched / max(1, len(script)), 3),
            "note": "Palavras sem tempo não foram reconhecidas no áudio."}


def detect_speakers(path: str, num_speakers: int = -1) -> dict:
    p = safe_path(path)
    seg_dir, emb = require("diar-segmentation"), require("diar-embedding")
    content_id(p)

    def compute(_a: Path) -> dict:
        import sherpa_onnx
        model = seg_dir / "model.int8.onnx"
        if not model.is_file():
            model = seg_dir / "model.onnx"
        y = audio_samples(p, 16000)
        with heavy_slot():
            diar = sherpa_onnx.OfflineSpeakerDiarization(sherpa_onnx.OfflineSpeakerDiarizationConfig(
                segmentation=sherpa_onnx.OfflineSpeakerSegmentationModelConfig(
                    pyannote=sherpa_onnx.OfflineSpeakerSegmentationPyannoteModelConfig(model=str(model)),
                    num_threads=config().threads),
                embedding=sherpa_onnx.SpeakerEmbeddingExtractorConfig(model=str(emb),
                                                                      num_threads=config().threads),
                clustering=sherpa_onnx.FastClusteringConfig(num_clusters=num_speakers, threshold=0.5),
                min_duration_on=0.3, min_duration_off=0.5))
            segs = [{"start": round(s.start, 3), "end": round(s.end, 3),
                     "speaker": f"Falante {s.speaker + 1}"}
                    for s in diar.process(y).sort_by_start_time()]
            del diar
        return {"speakers": len({s["speaker"] for s in segs}), "segments": segs,
                "note": "Agrupamento automático por timbre; não identifica pessoas."}

    return cached(p, "speakers", {"n": num_speakers}, compute)[0]


def extract_dialogue(path: str, language: str | None = None) -> dict:
    t = transcribe(path, language)
    try:
        spk = detect_speakers(path)["segments"]
    except OmniError:
        spk = []
    # onde duas vozes diferentes soam ao mesmo tempo, o texto de qualquer uma delas pode sair trocado ou incompleto
    crossed = [(max(x["start"], y["start"]), min(x["end"], y["end"])) for i, x in enumerate(spk) for y in spk[i + 1:]
               if x["speaker"] != y["speaker"]]
    crossed = [(a, b) for a, b in crossed if b - a >= 0.3]
    from .director import _audible
    spans = _audible(str(safe_path(path)), [(s["start"], s["end"]) for s in t["segments"]], keep_silent=True)
    lines = []
    for s, (start, end) in zip(t["segments"], spans):
        start, end = round(float(start), 3), round(float(end), 3)
        shared = [(min(end, k["end"]) - max(start, k["start"]), k["speaker"]) for k in spk]
        best = max(shared, default=(0, None))
        overlap = any(min(end, b) - max(start, a) >= 0.3 for a, b in crossed)
        lines.append({"start": start, "end": end, "speaker": best[1] if best[0] > 0 else None,
                      "text": s["text"], "uncertain": s["uncertain"] or overlap, "overlap": overlap})
    return {"language": t["language"], "lines": lines}
